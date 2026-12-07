# Holiday Rush analytics and alerts

## Build and check the supplier cube

From SC, with the existing supplier class compiled and the native fixture load committed, load the fact class before the cube class. Check each status before moving to the next command.

```objectscript
ZN "SC"
Set sc=$SYSTEM.OBJ.Load("/path/in/iris/HolidayRush.SupplierDeliveryFact.cls","ck") Do $SYSTEM.Status.DisplayError(sc)
Set sc=$SYSTEM.OBJ.Load("/path/in/iris/HolidayRush.SupplierDeliveryCube.cls","ck") Do $SYSTEM.Status.DisplayError(sc)
Set sc=##class(HolidayRush.SupplierDeliveryFact).Refresh() Do $SYSTEM.Status.DisplayError(sc)
Set sc=##class(%DeepSee.Utils).%BuildCube("HolidayRushSupplierDelivery",0,0) Do $SYSTEM.Status.DisplayError(sc)
```

Refresh replaces the one staged snapshot in a transaction. Rebuild the cube after the refresh commits and before using its measures. Run this sequence serially. The staged row count stays at 1,510 on a same-snapshot rerun. A cube rebuild failure must be surfaced and corrected before reading the new snapshot through Analytics. The original snapshot and its allocation logic remain in the existing supplier class. To check an empty cohort, run `Refresh("2026-11-19","2026-11-19")` and rebuild.

Run [supplier_delivery.mdx](supplier_delivery.mdx) in the SC Analyzer for the six-supplier breakdown. Remove the `ON ROWS` axis and preceding comma for the warehouse totals. The sample produces **672 / 1,277 = 52.623336%** for shipment commitment and **1,006 / 1,267 = 79.400158%** for PO requested date. The cube divides the aggregated on-time count by the aggregated due count. Use the paired due measure to mark a rate unavailable when the denominator is zero.

## Read the native SCBI business KPIs

The installer sends the four [definitions](supplier_kpi_definitions.json) to `/api/SC/scbi/v1/kpi/definitions` and reads each value back. `kpiMeasure` is the bare name of a cube measure. Use a SCO operator account authorized for the native analytics API to query these endpoints.

```sh
curl --fail-with-body --user "$IRIS_OPERATOR" 'http://127.0.0.1:52787/api/SC/scbi/v1/kpi/values/HolidayRushCommittedOnTimePercent'
curl --fail-with-body --user "$IRIS_OPERATOR" 'http://127.0.0.1:52787/api/SC/scbi/v1/kpi/values/HolidayRushCommittedDueOrders'
```

The second basis uses `HolidayRushRequestedOnTimePercent` and `HolidayRushRequestedDueOrders`. The native API returns a numeric zero for an empty cube rate. Interpret the rate as unavailable when its paired due count is zero. [Official KPI API](https://docs.intersystems.com/supplychain20261/csp/docbook/DocBook.UI.Page.cls?KEY=SCAPI_kpi)

## Preview or apply a humidity issue

Replay the saved forecast at its captured clock. Run the preview from the source root. It makes no requests.

```sh
forecast='fixtures/nws-hourly-replay.json'
python3 -B iris/humidity_alert.py --site LOC-WARE-001 --lat 40.2641 --lon -76.7954 --forecast "$forecast" --as-of 2026-12-02T17:24:10Z
```

Expect `risk` and `HR-HUM-LOC-WARE-001-20261203T0000Z` for 00:00–02:00 UTC at 82% and 85%. A raw NWS hourly JSON also works. Supply its exact official hourly URL with `--forecast-url` when omitted from the document. Live preview uses the fixed NWS `points` endpoint and its official `forecastHourly` link.

For a real manual apply use `--apply --iris-url http://127.0.0.1:52787 --iris-user "$IRIS_OPERATOR"` with an operator account authorized to read and create SCO issues. Enter the password at the prompt or pass it in the process environment as `HOLIDAY_RUSH_IRIS_PASSWORD`. Remote IRIS origins must use HTTPS. An overridden replay clock can apply only to a protected loopback test instance.

The default evaluates complete future hourly periods in the next 24 hours at a threshold of 80%, with a 12-hour update age limit. `missing_data`, `stale_forecast`, and `no_risk` are distinct. A risk selects the first qualifying pair. The stable UID identifies the site and UTC window start. Exact replays read the existing event, and incompatible records with that UID report a conflict. The issue uses native `status: "open"` and a JSON string in `issueData`. Only a matching GET confirms the stored event. Provider time, the qualifying interval, and the outdoor forecast scope remain on the issue.

The clean-install test verified the four native KPI values, six supplier rows, the protected inventory lookup, and an archived forecast that produced one issue after two runs. [Integrated smoke test](../verification/previous-acceptance.json).
