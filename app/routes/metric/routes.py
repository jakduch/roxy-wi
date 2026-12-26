import json
import time
from typing import Union, Literal

from flask import abort, render_template, request, jsonify, g, Response, stream_with_context
from flask_jwt_extended import jwt_required
from flask_pydantic import validate
from pydantic import IPvAnyAddress

from app.routes.metric import bp
import app.modules.db.server as server_sql
import app.modules.db.metric as metric_sql
import app.modules.db.service as service_sql
import app.modules.db.service_event as service_event_sql
from app.middleware import check_services, get_user_params
import app.modules.common.common as common
import app.modules.roxywi.metrics as metric
import app.modules.roxywi.common as roxywi_common
import app.modules.roxywi.auth as roxywi_auth
from app.modules.roxywi.class_models import DomainName, IpRequest
from app.modules.subscription.access import MANAGED_SERVICES, feature_required


@bp.before_request
@jwt_required()
@feature_required(MANAGED_SERVICES)
def before_request():
    """ Protect all the admin endpoints. """
    pass


def _active_metric_group():
    if not roxywi_common.check_user_group_for_flask():
        abort(403)
    return int(g.user_params['group_id'])


def _metric_server(server_ip):
    group_id = _active_metric_group()
    try:
        server = server_sql.get_server_by_ip(str(server_ip))
        if int(server.group_id) == group_id:
            return server
    except Exception:
        pass
    abort(403, 'Server does not belong to the active group')


def _metric_service_access(service, server):
    if service == 'waf':
        # WAF is a metric category, not a row in the services registry. Its
        # managed proxies are HAProxy and NGINX.
        allowed = any(getattr(server, proxy) and roxywi_auth.is_access_permit_to_service(proxy)
                      for proxy in ('haproxy', 'nginx'))
    elif service in ('haproxy', 'nginx', 'apache'):
        allowed = roxywi_auth.is_access_permit_to_service(service)
    else:
        abort(405, 'Wrong service')
    if not allowed:
        abort(403)


def _host_metric_target(server_ip):
    # The controller overview deliberately exposes local CPU/RAM to group
    # members. Every other target is a managed host requiring authorization.
    if str(server_ip) == '127.0.0.1':
        _active_metric_group()
        return str(server_ip)
    return _metric_server(server_ip).ip


@bp.route('/<service>')
@check_services
@get_user_params()
def metrics(service):
    group_id = _active_metric_group()
    worker_state = service_event_sql.worker_summary(group_id=group_id).get('metrics', {})
    # Metrics workers may run on another host. Keep historical charts available
    # for registered workers even when collection has stopped.
    services = '1' if worker_state else '0'
    servers = metric_sql.select_metrics_enabled_with_group(service, group_id) if worker_state else []

    kwargs = {
        'servers': servers,
        'service': service,
        'services': services,
        'service_desc': service_sql.select_service(service),
        'user_subscription': roxywi_common.return_user_subscription(),
        'lang': g.user_params['lang']
    }

    return render_template('metrics.html', **kwargs)


@bp.post('/<service>/charts/snapshot')
@check_services
@get_user_params()
def chart_snapshot(service):
    group_id = _active_metric_group()
    minutes = request.form.get('time_range', type=int) if 'time_range' in request.form else 30
    if service not in ('haproxy', 'nginx', 'apache') or minutes not in (30, 60, 180, 360, 720):
        return jsonify(error='Invalid chart parameters'), 400

    if not service_event_sql.worker_summary(group_id=group_id).get('metrics'):
        return jsonify({})
    servers = metric_sql.select_metrics_enabled_with_group(service, group_id)
    return jsonify(metric.dashboard_snapshot(service, servers, minutes, request.form.get('http') == '1'))


@bp.route('/cpu', methods=['POST'])
@get_user_params()
@validate()
def metrics_cpu(body: IpRequest):
    return jsonify(metric.show_cpu_metrics(_host_metric_target(body.ip)))


@bp.route('/ram', methods=['POST'])
@get_user_params()
@validate()
def metrics_ram(body: IpRequest):
    return jsonify(metric.show_ram_metrics(_host_metric_target(body.ip)))


@bp.route('/<service>/table-metrics')
@check_services
def table_metrics(service):
    if not roxywi_common.check_user_group_for_flask():
        abort(403)
    lang = roxywi_common.get_user_lang_for_flask()
    group_id = roxywi_common.get_user_group(id=1)

    if service in ('nginx', 'apache'):
        table_stat = metric_sql.select_service_table_metrics(service, group_id)
    else:
        table_stat = metric_sql.select_table_metrics(group_id)

    return render_template('ajax/table_metrics.html', table_stat=table_stat, service=service, lang=lang)


@bp.post('/<service>/<server_ip>')
@get_user_params()
@validate()
def show_metric(service: str, server_ip: Union[IPvAnyAddress, DomainName]):
    server = _metric_server(server_ip)
    _metric_service_access(service, server)
    server_ip = server.ip
    time_range = int(request.form.get('time_range', 30))

    if service in ('nginx', 'apache', 'waf'):
        return jsonify(metric.service_metrics(server_ip, server.hostname, service, time_range))
    elif service == 'haproxy':
        return jsonify(metric.haproxy_metrics(server_ip, server.hostname, time_range))

    return 'error: Wrong service'


@bp.post('/<service>/<server_ip>/http')
@check_services
@get_user_params()
@validate()
def show_http_metric(service: Literal['haproxy'], server_ip: Union[IPvAnyAddress, DomainName]):
    server = _metric_server(server_ip)
    time_range = int(request.form.get('time_range', 30))

    return jsonify(metric.haproxy_http_metrics(server.ip, server.hostname, time_range))


@bp.route('/<service>/<server_ip>/<is_http>/chart-stream')
@get_user_params()
@validate()
def chart_data(service: str, server_ip: Union[IPvAnyAddress, DomainName], is_http: int):
    if service not in ('haproxy', 'nginx', 'apache', 'waf') or is_http not in (0, 1):
        abort(400, 'Invalid chart parameters')
    target = _metric_server(server_ip)
    _metric_service_access(service, target)
    group_id = _active_metric_group()
    server_ip = target.ip

    def get_chart_data():
        while True:
            # Authorization may change after the HTTP response starts. Stop
            # the stream before reading another sample when it no longer holds.
            try:
                g.user_params = roxywi_common.get_users_params(service=service)
                node = _metric_server(server_ip)
                _metric_service_access(service, node)
                if (int(g.user_params['group_id']) != group_id
                        or node.server_id != target.server_id):
                    return
            except Exception:
                return
            json_metric = {}
            if service in ('nginx', 'apache', 'waf'):
                chart_metrics = metric_sql.select_metrics(server_ip, service, time_range=1)
                for i in chart_metrics:
                    json_metric['time'] = common.get_time_zoned_date(i['date'], '%H:%M:%S')
                    json_metric['value'] = str(i['conn'])
            elif service == 'haproxy' and not is_http:
                chart_metrics = metric_sql.select_metrics(server_ip, 'haproxy', time_range=1)
                for i in chart_metrics:
                    json_metric['time'] = common.get_time_zoned_date(i['date'], '%H:%M:%S')
                    json_metric['value'] = str(i['curr_con'])
                    json_metric['value1'] = str(i['cur_ssl_con'])
                    json_metric['value2'] = str(i['sess_rate'])
            else:
                chart_metrics = metric_sql.select_metrics(server_ip, 'http_metrics', time_range=1)
                for i in chart_metrics:
                    json_metric['time'] = common.get_time_zoned_date(i['date'], '%H:%M:%S')
                    json_metric['value'] = str(i['ok_ans'])
                    json_metric['value1'] = str(i['redir_ans'])
                    json_metric['value2'] = str(i['not_found_ans'])
                    json_metric['value3'] = str(i['err_ans'])
            yield f"data:{json.dumps(json_metric)}\n\n"
            time.sleep(60)

    response = Response(stream_with_context(get_chart_data()), mimetype="text/event-stream")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    return response
