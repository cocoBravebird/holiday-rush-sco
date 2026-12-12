#!/usr/bin/env python3
"""Install the Holiday Rush demo into a new disposable SCO container."""

import argparse
import base64
import csv
import datetime as dt
import getpass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parent
IMAGE = ('containers.intersystems.com/intersystems/supplychainorchestrator-community'
         '@sha256:b3f81d4a530251b9ed937125599b5f9c1fbde8f9b965b1a9f2098ec1febf6197')
CONTAINER_ID = re.compile(r'[0-9a-f]{64}')
FORECAST_FIXTURE = 'fixtures/nws-hourly-replay.json'
REVIEW_FORECAST_URL = 'https://github.com/cocoBravebird/holiday-rush-sco/blob/main/' + FORECAST_FIXTURE
DEMO_PATH = '/holiday-rush'
SAMPLE_QUERY = 'sku=PART002&location=LOC-WARE-001&asOf=2026-12-11'
TABLES = {
    'Location': ('locations', 'uid:ID name:Name type:Type status:Status city:City stateProvince:State country:Country coordinates:Coordinates latitude:Coordinates#0 longitude:Coordinates#1'),
    'Product': ('products', 'uid:ID name:Name type:Type productBrand:Brand productCategory:Category productFamily:Family'),
    'Carrier': ('carriers', 'uid:ID name:Name type:Type status:Status'),
    'Supplier': ('suppliers', 'uid:ID name:Name primaryLocationId:PrimaryLocation status:Status'),
    'PurchaseOrder': ('purchaseOrders', 'uid:ID supplierId:SupplierId orderStatus:Status orderPlacedDate:PlacedDate@ shipToLocationId:ShipTo requestedDeliveryDate:RequestedDeliveryDate@'),
    'PurchaseOrderLine': ('purchaseOrderLines', 'uid:ID purchaseOrderId:OrderId lineNumber:lineNumber productId:ProductId quantity:Quantity unitOfMeasure:UoM status:Status'),
    'SupplyShipment': ('supplyShipments', 'uid:ID supplierId:SupplierId carrierId:CarrierID destinationLocationId:DestinationId originLocationId:OriginId status:Status actualShipDate:ShipDate@ deliveredDateTime:DeliveryDate@ requestedTimeOfArrival:RequestedDeliveryDate@ committedTimeOfArrival:CommittedDeliveryDate@'),
    'SupplyShipmentLine': ('supplyShipmentLines', 'uid:ID supplyShipmentId:ShipmentId lineNumber:lineNumber purchaseOrderLineId:OrderLineId purchaseOrderId:OrderId purchaseOrderLineNumber:OrderLineNumber productId:ProductId quantityShipped:Quantity unitOfMeasure:UoM'),
    'ProductInventory': ('productInventory', 'uid:id siteLocationId:LocationId productId:ProductId quantity:Quantity quantityUom:UoM expirationDate:ExpirationDate@'),
}


def docker(*args, data=None, timeout=60):
    command = ['docker', *args]
    return subprocess.run(command, input=data, capture_output=True, text=True, timeout=timeout, check=True).stdout


def discard_failed_container(container, install_label, *, creation_uncertain=False):
    try:
        if container is None:
            matches = docker('ps', '-aq', '--no-trunc', '--filter', f'label={install_label}', timeout=10).split()
            if len(matches) > 1 or (matches and not CONTAINER_ID.fullmatch(matches[0])):
                raise ValueError('Unexpected Docker container lookup result')
            container = matches[0] if matches else None
        if container is not None:
            try:
                docker('rm', '--force', '--volumes', container, timeout=30)
            except subprocess.CalledProcessError as error:
                if 'no such container' not in (error.stderr or '').lower():
                    raise
            return
        if not creation_uncertain:
            return
    except (OSError, subprocess.SubprocessError, ValueError, KeyboardInterrupt):
        pass
    print(f'Demo cleanup could not be confirmed. To identify the failed attempt, run '
          f'docker ps -a --no-trunc --filter label={install_label}', file=sys.stderr)


def quoted(value):
    if any(char in value for char in '\r\n\0'):
        raise ValueError('Unexpected line break or NUL in ObjectScript value')
    return '"' + value.replace('"', '""') + '"'


def iris(container, commands, *, namespace='SC', timeout=80, sensitive=False):
    lines = [*commands, 'write "HOLIDAY:OK",!', 'halt', '']
    out = docker('exec', '-i', container, 'iris', 'session', 'IRIS', '-U', namespace,
                 data='\n'.join(lines), timeout=timeout)
    errors = [line for line in out.splitlines() if re.search(r'ERROR #|<SYNTAX>|<UNDEFINED>|<CLASS DOES NOT EXIST>|HOLIDAY:ERROR', line)]
    if 'HOLIDAY:OK' not in out or errors:
        message = 'IRIS step failed'
        if errors and not sensitive:
            message += '\n' + '\n'.join(errors[:4])
        raise RuntimeError(message)
    return out


def seed_commands(dataset):
    files = json.loads((ROOT/'preflight'/'crunchco-baseline.json').read_text())['files']
    counts = {}
    commands = ['tstart']
    for table, (filename, field_map) in TABLES.items():
        name = filename + '.csv'
        raw = (dataset/name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != files[name]['sha256']:
            raise ValueError(f'Fixture differs from the contest snapshot: {name}')
        columns, keys = zip(*(pair.split(':') for pair in field_map.split()))
        placeholders = ["CAST(NULLIF(?, '') AS TIMESTAMP)" if key.endswith('@') else '?' for key in keys]
        sql = f'INSERT INTO SC_Data.{table} ({",".join(columns)}) VALUES ({",".join(placeholders)})'
        commands.extend([
            f'set stmt=##class(%SQL.Statement).%New(),sc=stmt.%Prepare({quoted(sql)}),loaded=0',
            'if $SYSTEM.Status.IsError(sc) do $SYSTEM.Status.DisplayError(sc) trollback  halt',
        ])
        rows = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''))
        count = 0
        for row in rows:
            values = []
            for key in keys:
                column, _, position = key.rstrip('@').partition('#')
                value = row[column]
                if value and position:
                    value = value.split(',')[int(position)].strip()
                if value and key.endswith('@'):
                    value = dt.datetime.fromisoformat(value).isoformat(sep=' ')
                values.append(quoted(value))
            count += 1
            commands.extend([
                f'set result=stmt.%Execute({",".join(values)}) if result.%SQLCODE=0 set loaded=loaded+1',
                f'if result.%SQLCODE<0 write "HOLIDAY:ERROR:{table}:{count}:",result.%Message,! trollback  halt',
            ])
        commands.append(f'if loaded\'={count} write "HOLIDAY:ERROR:{table}:row count",! trollback  halt')
        counts[table] = count
    commands.append('tcommit')
    return commands, counts


def assert_counts(container, counts):
    checks = []
    for table in counts:
        query = 'SELECT COUNT(*) FROM SC_Data.' + table
        checks.append(f'set result=##class(%SQL.Statement).%ExecDirect(,{quoted(query)}) do result.%Next() write "HOLIDAY:COUNT:{table}:",result.%GetData(1),!')
    actual = iris(container, checks)
    observed = dict(re.findall(r'HOLIDAY:COUNT:(\w+):(\d+)', actual))
    if {table: int(count) for table, count in observed.items()} != counts:
        raise RuntimeError('Seeded row counts did not match the fixture')


def load_sources(container):
    commands = []
    for name in ('HolidayRush.SupplierDelivery.cls', 'HolidayRush.SupplierDeliveryFact.cls',
                 'HolidayRush.SupplierDeliveryCube.cls', 'HolidayRush.WarehouseDashboard.cls',
                 'HolidayRush.NextLotREST.cls'):
        path = '/tmp/' + name
        docker('cp', str(ROOT/'iris'/name), f'{container}:{path}')
        commands.extend([
            f'set sc=$SYSTEM.OBJ.Load({quoted(path)},"ck")',
            'if $SYSTEM.Status.IsError(sc) do $SYSTEM.Status.DisplayError(sc) halt',
        ])
    iris(container, commands)
    dashboard = ROOT/'iris'/'warehouse_dashboard.html'
    docker('cp', str(dashboard), f'{container}:/tmp/holiday-rush-warehouse.html')


def replay_weather(container, forecast, operator, password):
    path, checked_at = forecast
    weather_source = ROOT/'iris'/'humidity_alert.py'
    docker('cp', str(weather_source), f'{container}:/tmp/holiday-rush-humidity.py')
    docker('cp', str(path), f'{container}:/tmp/holiday-rush-forecast.json')
    command = ['docker', 'exec', '-e', 'HOLIDAY_RUSH_IRIS_PASSWORD', container, 'python3', '-B',
               '/tmp/holiday-rush-humidity.py', '--site', 'LOC-WARE-001', '--lat', '40.2641', '--lon', '-76.7954',
               '--forecast', '/tmp/holiday-rush-forecast.json', '--as-of', checked_at, '--apply',
               '--iris-url', 'http://127.0.0.1:52773', '--iris-user', operator]
    result = subprocess.run(command, env={**os.environ, 'HOLIDAY_RUSH_IRIS_PASSWORD': password}, capture_output=True,
                            text=True, timeout=30)
    if result.returncode:
        raise RuntimeError('The archived weather replay could not be verified')
    receipt = json.loads(result.stdout)
    issued = receipt.get('issue', {})
    if receipt.get('mode') != 'archived_forecast_replay' or issued.get('state') not in ('created', 'duplicate', 'verified_present'):
        raise RuntimeError('The sample archive did not produce a verified warehouse issue')
    return {'state': issued['state'], 'issueId': receipt['uid'], 'source': receipt['weatherSource']}


def install_native_kpis(container, forecast):
    check = 'if $SYSTEM.Status.IsError(sc) write "HOLIDAY:ERROR:KPI setup",! halt'
    iris(container, [
        'set sc=##class(HolidayRush.SupplierDeliveryFact).Refresh()', check,
        'set sc=##class(%DeepSee.Utils).%BuildCube("HolidayRushSupplierDelivery",0,0)', check,
    ])
    user = 'holidaysetup' + secrets.token_hex(6)
    password = 'H!' + secrets.token_hex(20) + '7z'
    fields = ','.join(quoted(v) for v in (user, '%All', password, 'Temporary demo installer', 'SC', '', ''))
    iris(container, [f'set sc=##class(Security.Users).Create({fields},0,1,"")', check],
         namespace='%SYS', sensitive=True)
    session = base64.b64encode(f'{user}:{password}'.encode()).decode('ascii')
    api = 'http://127.0.0.1:52773/api/SC/scbi/v1/kpi/'

    def request(path, body=None):
        config = [f'url = "{api + path}"', f'header = "Authorization: Basic {session}"',
                  'header = "Accept: application/json"']
        if body is not None:
            config.extend(['request = "POST"', 'header = "Content-Type: application/json"',
                           'data-binary = ' + json.dumps(json.dumps(body, separators=(',', ':')))])
        output = docker('exec', '-i', container, 'curl', '--silent', '--show-error', '--max-time', '12',
                        '--config', '-', '--write-out', '\n%{http_code}', data='\n'.join(config)+'\n')
        payload, code = output.rsplit('\n', 1)
        if int(code) not in (200, 201):
            raise RuntimeError(f'Native KPI {path} returned HTTP {code}')
        return json.loads(payload)

    completed = False
    try:
        definitions = json.loads((ROOT/'iris'/'supplier_kpi_definitions.json').read_text())
        names = []
        for definition in definitions:
            name = definition['name']
            if request('definitions', definition).get('name') != name:
                raise RuntimeError(f'SCO did not confirm registration of {name}')
            readback = request('values/'+name)
            if readback.get('kpiName') != name or not readback.get('values'):
                raise RuntimeError(f'SCO did not return a value for {name}')
            names.append(name)
        weather = replay_weather(container, forecast, user, password) if forecast else None
        completed = True
        return names, weather
    finally:
        try:
            iris(container, [f'set sc=##class(Security.Users).Delete({quoted(user)})', check], namespace='%SYS')
        except (OSError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt):
            if completed:
                raise
            print('Temporary SCO setup user cleanup failed. The failed demo container will be discarded.',
                  file=sys.stderr)


def configure_reader(container, name, password):
    check = 'if $SYSTEM.Status.IsError(sc) write "HOLIDAY:ERROR:access setup",! halt'
    user_args = ','.join(quoted(v) for v in (name, 'HolidayRushRead', password, 'Holiday Rush demo reader', 'SC', '', ''))
    iris(container, [
        'set sc=##class(Security.Resources).Create("HolidayRushNextLot","Holiday Rush demo","",0)', check,
        'set sc=##class(Security.Roles).Create("HolidayRushRead","Read dashboard and inventory","HolidayRushNextLot:U,%DB_SC:R","")', check,
        f'set sc=##class(Security.Users).Create({user_args},0,1,"")', check,
    ], namespace='%SYS', sensitive=True)
    grants = []
    for table in ('SC_Data.ProductInventory', 'HolidayRush.SupplierDeliveryFact', 'SC_Data.Supplier', 'SC_Data.Issue'):
        sql = f'GRANT SELECT ON {table} TO HolidayRushRead'
        grants.extend([
            f'set rs=##class(%SQL.Statement).%ExecDirect(,{quoted(sql)})',
            f'if rs.%SQLCODE<0 write "HOLIDAY:ERROR:read grant for {table}",! halt',
        ])
    iris(container, [*grants,
        'set sc=##class(HolidayRush.NextLotREST).Install()', check,
    ])


def wait_for_iris(container):
    deadline = time.monotonic() + 50
    while time.monotonic() < deadline:
        try:
            if re.search(r'status:\s+running', docker('exec', container, 'iris', 'list', timeout=5), re.I):
                return
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            pass
        time.sleep(1)
    raise RuntimeError('IRIS did not become ready in the new container')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def configure_browser_challenge(container):
    # Only the bundled gateway of this new, disposable demo. IRIS still
    # enforces authentication and the database keeps its existing permissions.
    config = r'''
<LocationMatch "^/holiday-rush/(dashboard|overview|next-lot)$">
    Header always set WWW-Authenticate "Basic realm=\"Holiday Rush\"" "expr=%{REQUEST_STATUS} == 401"
</LocationMatch>
'''
    docker('exec', '-i', container, 'sh', '-ec', '''
        cd /usr/irissys/httpd
        cat >> conf/httpd-local.conf
        bin/httpd -d "$PWD" -f "$PWD/conf/httpd.conf" -c "Listen 52773" -t
        bin/httpd -d "$PWD" -f "$PWD/conf/httpd.conf" -c "Listen 52773" -k graceful
    ''', data=config)


def verify_browser_challenge(opener, route, url):
    deadline = time.monotonic() + 10
    while True:
        try:
            with opener.open(url, timeout=3):
                raise RuntimeError(f'Anonymous access unexpectedly succeeded for {route}')
        except HTTPError as error:
            with error:
                if error.code != 401:
                    raise RuntimeError(f'Expected HTTP 401 for {route}, got {error.code}') from None
                if error.headers.get_all('WWW-Authenticate') == ['Basic realm="Holiday Rush"']:
                    return
        except (URLError, TimeoutError):
            pass  # The graceful gateway reload may still be finishing.
        if time.monotonic() >= deadline:
            raise RuntimeError(f'Missing HTTP Basic browser challenge for {route}')
        time.sleep(0.25)


def verify_gateway(endpoints, reader, password):
    authorization = base64.b64encode(f'{reader}:{password}'.encode()).decode('ascii')
    opener = build_opener(ProxyHandler({}), NoRedirect())
    deadline = time.monotonic() + 20
    for route, url in endpoints.items():
        verify_browser_challenge(opener, route, url)
        request = Request(url, headers={'Authorization': f'Basic {authorization}'})
        while True:
            try:
                with opener.open(request, timeout=3) as response:
                    if response.status != 200:
                        raise RuntimeError(f'Demo route {route} returned HTTP {response.status}: {url}')
                break
            except (URLError, TimeoutError) as error:
                status = getattr(error, 'code', None)
                if status in (401, 403) or time.monotonic() >= deadline:
                    detail = f'HTTP {status}' if status is not None else type(error).__name__
                    raise RuntimeError(f'Demo route {route} failed its authenticated check ({detail}): {url}') from None
                time.sleep(0.5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--name', default='holiday-rush-demo')
    parser.add_argument('--port', type=int, help='Publish the web gateway on this loopback port')
    parser.add_argument('--reader', help='Username for the dashboard and inventory API, with a password provided privately')
    parser.add_argument('--forecast-replay', help='Register the labeled alert from a local forecast JSON file or the official GitHub fixture link')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', args.name):
        parser.error('--name must be a Docker container name')
    if args.port is not None and (not 1024 <= args.port <= 65535 or not args.reader):
        parser.error('--port requires a loopback port from 1024 to 65535 and --reader')
    commands, counts = seed_commands(args.dataset)
    forecast = None
    if args.forecast_replay:
        forecast_path = (ROOT / FORECAST_FIXTURE if args.forecast_replay == REVIEW_FORECAST_URL
                         else Path(args.forecast_replay))
        try:
            archive = json.loads(forecast_path.read_bytes())
        except (OSError, ValueError) as error:
            parser.error(f'Unable to read forecast JSON: {error}. Use the bundled {FORECAST_FIXTURE}.')
        if not isinstance(archive, dict):
            parser.error('--forecast-replay expects a JSON object')
        checked_at = archive.get('checkedAt')
        if archive.get('warehouseId') != 'LOC-WARE-001' or not isinstance(checked_at, str):
            parser.error('--forecast-replay expects the normalized official forecast archive for LOC-WARE-001')
        forecast = (forecast_path.resolve(), checked_at)
    password = None
    if args.reader:
        password = os.environ.get('HOLIDAY_RUSH_READER_PASSWORD') or getpass.getpass('Demo inventory reader password: ')
        if not password:
            parser.error('The reader password must be nonempty')
    network = (['--publish', f'127.0.0.1:{args.port}:52773'] if args.port is not None else ['--network', 'none'])
    gateway = f'http://127.0.0.1:{args.port}{DEMO_PATH}' if args.port is not None else None
    endpoints = {} if gateway is None else {
        'dashboard': f'{gateway}/dashboard',
        'overview': f'{gateway}/overview',
        'nextLotExample': f'{gateway}/next-lot?{SAMPLE_QUERY}',
    }
    install_label = 'org.holiday-rush.install=' + secrets.token_hex(16)
    container = None
    try:
        try:
            created = docker('create', '--rm', '--name', args.name, '--label', 'org.holiday-rush.demo=true',
                             '--label', install_label, *network, IMAGE).strip()
            if not CONTAINER_ID.fullmatch(created):
                raise RuntimeError('Docker did not return a full container ID')
            container = created
            docker('start', container)
        except subprocess.CalledProcessError as error:
            raise SystemExit((error.stderr or '').strip() or 'Unable to start the demo container') from None
        wait_for_iris(container)
        iris(container, commands, timeout=150)
        assert_counts(container, counts)
        load_sources(container)
        kpis, weather = install_native_kpis(container, forecast)
        if args.reader:
            configure_reader(container, args.reader, password)
        if endpoints:
            configure_browser_challenge(container)
            verify_gateway(endpoints, args.reader, password)
    except BaseException as error:
        discard_failed_container(container, install_label, creation_uncertain=isinstance(
            error, (subprocess.TimeoutExpired, KeyboardInterrupt)))
        raise
    print(json.dumps({'container': args.name, 'namespace': 'SC', 'loadedRows': counts, 'nativeBusinessKpis': kpis,
                      'forecastReplay': weather,
                      'gateway': gateway, 'verifiedEndpoints': endpoints}, indent=2))


if __name__ == '__main__':
    main()
