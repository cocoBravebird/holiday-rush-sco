# Holiday Rush Supply Chain

**TL;DR** Start a local InterSystems Supply Chain Orchestrator demo with the official CrunchCo snapshot. Open the warehouse dashboard to check supplier deliveries, look up the next shippable lot, and read registered outdoor humidity alerts.

## Install the demo

Use Python 3.10 or later and Docker. Extract the ZIP or clone the repository, then open a terminal in the folder containing `install_demo.py`. The demo runs the official SCO Community Edition image in a new disposable container. Choose an unused loopback port for the protected dashboard. The first run may pull the pinned image. With the image cached, the bundled data and archived forecast can run locally without a live weather request.

```sh
python3 -B install_demo.py --dataset fixtures/crunchco --port 52787 --reader holiday-reader --forecast-replay fixtures/nws-hourly-replay.json
```

Enter a password for the local demo reader at the prompt. The installer checks the fixture hashes, loads nine native SCO tables, compiles the IRIS classes, builds the supplier cube, registers four SCO business KPIs and records the labeled archive alert. Open the `verifiedEndpoints.dashboard` URL it prints as `holiday-reader`, using the password you just entered. With the port above, the dashboard is [http://127.0.0.1:52787/holiday-rush/dashboard](http://127.0.0.1:52787/holiday-rush/dashboard). The reader role has read-only access to the dashboard data.

All three routes use the IRIS web application prefix `/holiday-rush`. The shorter addresses `/dashboard`, `/overview`, and `/next-lot` at the gateway root return 404. Use the full URLs from `verifiedEndpoints`, which the installer checks with your reader credentials before reporting success.

Use the local file `fixtures/nws-hourly-replay.json` for both forecast commands. The installer also recognizes the GitHub URL for that file and reads the copy in your checkout.

## Try the warehouse workflow

1. Check supplier deliveries by commitment and requested date. At the sample cutoff of December 11, 2026, 672 of 1,277 orders with understood commitments arrived on time and in full. Of 1,267 orders due by requested date, 1,006 arrived on time and in full. Use the due-order count with each rate. A zero denominator means the rate is unavailable. [Supplier calculation](iris/SupplierDelivery.README.md) · [Native analytics and issues](iris/HolidayRush.Analytics.md)
2. Look up the next lot that is in stock and stays shippable beyond the next three weeks. The request below returns 1,560 units of PART002 expiring January 2, 2027. [Inventory API](iris/README.md)

   ```sh
   curl --user holiday-reader 'http://127.0.0.1:52787/holiday-rush/next-lot?sku=PART002&location=LOC-WARE-001&asOf=2026-12-11'
   ```

3. Open Humidity alerts. The saved NWS outdoor forecast produced the archived replay issue `HR-HUM-LOC-WARE-001-20261203T0000Z`. It covers December 3, 2026, 00:00–02:00 UTC, with relative humidity of 82% and 85% in the two hours. The inventory and supplier figures use the separate December 11 business snapshot.

   To check the forecast input without Docker, run the archive preview.

   ```sh
   python3 -B iris/humidity_alert.py --site LOC-WARE-001 --lat 40.2641 --lon -76.7954 --forecast fixtures/nws-hourly-replay.json --as-of 2026-12-02T17:24:10Z
   ```

While the demo is running, check the overview with the same reader account. The expected result has six suppliers, 672/1,277 committed and 1,006/1,267 requested on-time orders, plus one labeled archive alert for `LOC-WARE-001`. [Previous native and browser checks](verification/previous-acceptance.json)

```sh
curl --fail-with-body --user holiday-reader 'http://127.0.0.1:52787/holiday-rush/overview?location=LOC-WARE-001'
```

Remove the disposable demo after a successful install. Use the name reported by the installer if you passed `--name`.

```sh
docker stop holiday-rush-demo
```

After a failed install you can rerun the command once the reported problem is fixed. The installer removes the container it created. If Docker cannot confirm cleanup, it prints a lookup command for that attempt. If the requested name already belongs to another container, use `--name` to choose a new one and select a free `--port`.

Run the installer from an interactive terminal for the demo reader password prompt. Keep the password for dashboard sign-in while that container is running.

[Official contest and requirements](https://community.intersystems.com/post/intersystems-programming-contest-holiday-rush-supply-chain) · [NWS Weather API](https://www.weather.gov/documentation/services-web-api)

## Verify an extracted copy

Run these checks from the folder containing `SHA256SUMS` and `install_demo.py`. On Linux, `sha256sum -c SHA256SUMS` is an alternative to `shasum`.

```sh
shasum -a 256 -c SHA256SUMS
python3 -B preflight/audit_crunchco.py fixtures/crunchco | diff -u preflight/crunchco-baseline.json -
python3 -B install_demo.py --help
python3 -B -m unittest discover -s preflight -p test_install_cleanup.py
```

## Data and runtime

- The original source in this entry is available under the [MIT license](LICENSE), copyright Holiday Rush contributors.
- The files in `fixtures/crunchco/` are unmodified contest sample CSVs from the [pinned InterSystems repository](https://github.com/isc-chlangle/sc-developer-contest-setup/tree/90f15b90705043aab2cd79092db925acc3604a62/dataset). The upstream MIT notice is included in that folder and covers those CSVs. The installer imports nine tables and the preflight uses all 17 files so its counts and baseline can be recomputed offline.
- The file `fixtures/nws-hourly-replay.json` preserves a normalized NWS outdoor forecast, retrieved at `2026-12-02T17:24:10Z`. It is a forecast replay for the fixture warehouse and carries no indoor reading. See the [original hourly source](https://api.weather.gov/gridpoints/CTP/109,38/forecast/hourly), [official points lookup](https://api.weather.gov/points/40.2641,-76.7954) and [NWS data notice](https://www.weather.gov/disclaimer).
- The installer pins the registry image index `containers.intersystems.com/intersystems/supplychainorchestrator-community@sha256:b3f81d4a530251b9ed937125599b5f9c1fbde8f9b965b1a9f2098ec1febf6197`, which lists Linux ARM64 and AMD64 images. The demo was run on an ARM64 Mac with Docker. Use of the InterSystems SCO Community Edition runtime is governed by InterSystems' applicable product terms. The archive contains only the entry and its inputs. See the [official SCO Community Edition setup](https://github.com/intersystems-community/sco-community-setup-example/tree/6e0119435e209739f59cb325ce68c5f5433b1f76).

## Contest entry

Holiday Rush Supply Chain is an [InterSystems Open Exchange #50](https://openexchange.intersystems.com/contest/50) entry for the CrunchCo warehouse scenario. The workflow combines delivery performance from an IRIS Analytics Cube and SCO Business KPIs, next-expiring eligible inventory from a REST lookup, and registered outdoor humidity risks from SCO Issue Management. The dashboard is a single place for the warehouse manager to use all three.

## Technology Bonus Table

These claims refer to the [December 12 contest build](https://github.com/cocoBravebird/holiday-rush-sco/tree/097801689f9897a2e885ac55aad8ce96e4acddf3). The CrunchCo source CSVs are unchanged.

| Bonus Title | Proof | Added |
| --- | --- | :---: |
| Build Your Own Dataset | The new [supplier delivery fact table](https://github.com/cocoBravebird/holiday-rush-sco/blob/097801689f9897a2e885ac55aad8ce96e4acddf3/iris/HolidayRush.SupplierDeliveryFact.cls#L3-L45) stores one row per purchase order with separate due and on-time flags for committed and requested dates. The [installer](https://github.com/cocoBravebird/holiday-rush-sco/blob/097801689f9897a2e885ac55aad8ce96e4acddf3/install_demo.py#L174-L182) populates it and builds the [cube](https://github.com/cocoBravebird/holiday-rush-sco/blob/097801689f9897a2e885ac55aad8ce96e4acddf3/iris/HolidayRush.SupplierDeliveryCube.cls#L5). The [dashboard query](https://github.com/cocoBravebird/holiday-rush-sco/blob/097801689f9897a2e885ac55aad8ce96e4acddf3/iris/HolidayRush.WarehouseDashboard.cls#L63-L76) reads this table to compare the two measures across six suppliers. | + |
| Docker Container Usage | The Python installer [pins the SCO image](https://github.com/cocoBravebird/holiday-rush-sco/blob/097801689f9897a2e885ac55aad8ce96e4acddf3/install_demo.py#L24-L25) and [configures and starts Docker](https://github.com/cocoBravebird/holiday-rush-sco/blob/097801689f9897a2e885ac55aad8ce96e4acddf3/install_demo.py#L353-L376). Follow the [launch and inventory lookup commands](https://github.com/cocoBravebird/holiday-rush-sco/blob/097801689f9897a2e885ac55aad8ce96e4acddf3/README.md#L5-L27) to find the next eligible lot of PART002. | + |
| Video | [Watch the warehouse demo (35 seconds)](https://github.com/cocoBravebird/holiday-rush-sco/blob/097801689f9897a2e885ac55aad8ce96e4acddf3/demo/holiday-rush-sco-demo.mp4). At 0:06 Sam looks up PART004 and finds the 93-unit lot outside the 21-day exclusion window. At 0:14 compare supplier dates, then at 0:25 check the archived outdoor humidity alert. | + |
