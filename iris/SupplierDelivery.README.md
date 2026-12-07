# Holiday Rush supplier delivery

In the SC terminal, load the class and then run the sample snapshot.

```objectscript
ZN "SC"
Set sc=$SYSTEM.OBJ.Load("/path/in/iris/HolidayRush.SupplierDelivery.cls","ck") Do $SYSTEM.Status.DisplayError(sc)
Do ##class(HolidayRush.SupplierDelivery).Run()
```

The default cohort starts on 2026-11-20 and ends at the close of 2026-12-11. `Run(asOf,cohortStart)` emits the total and supplier rollups from the four native SCO tables. Counts are purchase orders. Rates are percentages and are null when the denominator is zero.

Each line accumulates positive `quantityShipped` from matching `Delivered` shipments by actual arrival time. A receipt at or before the end of the snapshot day qualifies. A line first qualifies when cumulative quantity reaches the order quantity. The last completed line determines the order completion time. The join checks order, order line, supplier, and unit. The native joins also check SKU, destination location, and purchase line number. The fact flags record the checks applied. Duplicate shipment/line pairs and invalid links contribute no receipt. The class assumes the sample's `Open`, `Closed`, `FullShip`, and `PartialShip` order statuses and `Active`, positive order lines.

The primary target is a single committed calendar day shared by the verified `Shipped` or `Delivered` headers already shipped by the snapshot. Missing or ambiguous evidence and conflicting dates have separate buckets. Requested date is the reference target. Future dates sit outside the denominator. A due order counts as on time, late, or incomplete, including incomplete orders without receipts. The commitment is the value saved in the sample snapshot. Original promise revisions and their availability times are unavailable. The shipped and committed business times come from `SC_Data.SupplyShipment.actualShipDate` and `committedTimeOfArrival` in the contest image. Missing schema, SQL errors, and empty results have distinct outcomes.

## Acceptance

| Target | Due orders | On time | Late | Incomplete | Future | Unknown | Conflicting |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Snapshot shipment commitment | 1,277 | 672 | 578 | 27 | 83 | 150 | 0 |
| PO requested date | 1,267 | 1,006 | 229 | 32 | 243 | 0 | 0 |

With the official fixture, expect 1,510 facts across six suppliers. The known `00812bea-05f0-48c2-ab26-5ac8e4ee4bcf` order completes on 2026-11-29 at 09:00 after quantities 47 and 53. On the official ARM64 SCO image, all six supplier rollups matched the separate CSV baseline. The synthetic 60 + 40 case was incomplete before the second shipment, then late against the requested date and `conflicting` against the inconsistent commitments after receipt. The test rolled back the synthetic PO. An empty cohort returned zero denominators and null rates. Callers need Read on the mapped databases and SELECT on all four native tables. [Native IRIS result](../verification/previous-acceptance.json).

`##class(HolidayRush.SupplierDelivery).Facts(asOf,cohortStart)` returns the computed rows for Analytics Cube staging. The key is `(asOf, cohortStart, purchaseOrderId)`. Supplier and dates are dimensions. Sum `committedDue` and `committedOnTime` for the main ratio, and use their requested counterparts for the comparison. The installer builds the companion cube and registers its measures in [Holiday Rush analytics and alerts](HolidayRush.Analytics.md). [CSV baseline](../preflight/crunchco-baseline.json) · [Native split-delivery witness](../verification/previous-acceptance.json)
