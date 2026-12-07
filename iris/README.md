# Holiday Rush next-lot API

The route reads the native SCO inventory table. `asOf` is the snapshot's business-calendar date. The earliest allowed timestamp is midnight on `asOf + 22 days`. Expiry uses the database's calendar and timestamp. Exact expiry ties sort by inventory `uid`.

## Install in SC

1. As an administrator, create the `HolidayRushNextLot` web access resource in the IRIS Management Portal. Grant its Use permission to a dedicated `HolidayRushRead` role. Give that role Read access to the databases holding the compiled classes and their mapped data in `SC`. In the `SC` SQL shell, grant `SELECT` on `SC_Data.ProductInventory`, `HolidayRush.SupplierDeliveryFact`, `SC_Data.Supplier`, and `SC_Data.Issue` to `HolidayRushRead`. Assign the role to an existing test user.
2. Build the [supplier snapshot and cube](HolidayRush.Analytics.md), compile the dashboard and REST classes, and copy `warehouse_dashboard.html` to `/tmp/holiday-rush-warehouse.html` in the IRIS container. The [demo installer](../install_demo.py) does this on a fresh instance. For a manual setup, run the application installer after both classes compile.

   ```objectscript
   ZN "SC"
   Set sc=$SYSTEM.OBJ.Load("/path/in/iris/HolidayRush.WarehouseDashboard.cls","ck") Do $SYSTEM.Status.DisplayError(sc)
   Set sc=$SYSTEM.OBJ.Load("/path/in/iris/HolidayRush.NextLotREST.cls","ck") Do $SYSTEM.Status.DisplayError(sc)
   Set sc=##class(HolidayRush.NextLotREST).Install() Do $SYSTEM.Status.DisplayError(sc)
   ```

3. Verify the web application `/holiday-rush` in the Management Portal. It dispatches to `HolidayRush.NextLotREST` in `SC`, requires the `HolidayRushNextLot` resource, and enables Password authentication only. The installer refuses to replace an existing application. If you use a separate Web Gateway, route this prefix to the same IRIS instance.

## Local HTTP acceptance

With the official inventory fixtures loaded in an isolated instance, set `IRIS_USER` to the test username. Curl prompts for its password.

```sh
curl -i --user "$IRIS_USER" 'http://127.0.0.1:52773/holiday-rush/next-lot?sku=PART002&location=LOC-WARE-001&asOf=2026-12-11'
```

| Case | Expected |
| --- | --- |
| Request above | 200 JSON with `sku=PART002`, `location=LOC-WARE-001`, `asOf=2026-12-11`, `lotId=1c9129bd-4003-4e36-a232-46e49e7400e1`, `expiresAt=2027-01-02 16:48:00`, numeric `quantity=1560`, and `unit=Each` |
| Same date and location, `sku=PART004` | 200 with the January 4 lot `7c6c1fec-05e8-4c04-864c-c1be8d6d942e`. The January 1 lot is excluded for the entire day. An otherwise eligible synthetic lot at January 2 midnight qualifies. |
| Two synthetic positive lots with identical expiry and keys other than their IDs | 200 with the first ID in the database's `uid` ordering, even when the other lot has more stock. |
| Valid unknown SKU or location | 404 JSON `no_eligible_lot` |
| Omitted or repeated parameter, malformed identifier, or impossible date such as `2026-02-30` | 400 JSON `invalid_parameters`. Identifiers allow 1–64 ASCII letters, digits, dots, underscores and hyphens, starting with a letter or digit. |
| SQL preparation or execution failure in an isolated instance | 500 JSON `inventory_query_failed` |
| Anonymous request | Authentication challenge or access denial before dispatch, with no inventory payload |

The SELECT and fixture result were verified earlier in [native SCO](../verification/previous-acceptance.json) and [the CSV baseline](../preflight/crunchco-baseline.json). The official ARM64 SCO image compiled the class and answered 12 loopback HTTP acceptance cases using 120 official inventory records and six planted boundary records. The test reader had the dedicated web resource, database read access, and one SQL SELECT grant. Temporarily removing that grant produced HTTP 500 with `inventory_query_failed`. Restoring the grant restored HTTP 200. [Native HTTP acceptance evidence](../verification/previous-acceptance.json).
