#!/usr/bin/env python3
"""Recompute the Holiday Rush preflight from 17 CSVs using the standard library."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import cache
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re


START = date(2026, 11, 20)
AS_OF = date(2026, 12, 11)
PLAN_END = date(2027, 1, 31)
LAST_EXCLUDED_EXPIRY = AS_OF + timedelta(days=21)
TEMPLATE = "90f15b90705043aab2cd79092db925acc3604a62"
SAMPLE_HASH = "d844aa788f094f08db19355d433b829aafaced0df1d0955a8a4425e4cf483611"
KEYS = {
    "BOM": "bomid", "carriers": "ID", "customers": "ID", "demandPlan": "ID",
    "inventoryThresholds": "id", "locations": "ID", "productInventory": "id",
    "products": "ID", "purchaseOrderLines": "ID", "purchaseOrders": "ID",
    "salesOrderLines": "ID", "salesOrders": "ID", "salesShipmentLines": "ID",
    "salesShipments": "ID", "suppliers": "ID", "supplyShipmentLines": "ID",
    "supplyShipments": "ID",
}


@cache
def timestamp(value):
    if not value:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}:\d{2})?", value):
        raise ValueError(f"Unexpected sample date or timestamp: {value!r}")
    return datetime.fromisoformat(value)


def day(value):
    stamp = timestamp(value)
    return stamp.date() if stamp is not None else None


@cache
def quantity(value):
    number = Decimal(value)
    if not number.is_finite():
        raise ValueError(f"Non-finite quantity: {value!r}")
    return number


def json_quantity(number):
    return int(number) if number == int(number) else format(number.normalize(), "f")


def date_profile(values):
    stamps = [timestamp(value) for value in values if value]
    days = [stamp.date() for stamp in stamps]
    return {
        "min": min((value for value in values if value), default=None),
        "max": max((value for value in values if value), default=None),
        "blank": len(values) - len(stamps),
        "before_2026_11_20": sum(d < START for d in days),
        "on_snapshot_day": days.count(AS_OF),
        "after_snapshot": sum(d > AS_OF for d in days),
        "after_2027_01_31": sum(d > PLAN_END for d in days),
    }


def load_dataset(directory):
    wanted = {name + ".csv" for name in KEYS}
    found = {p.name for p in directory.iterdir() if p.is_file() and p.suffix.lower() == ".csv"}
    if found != wanted:
        raise ValueError(f"CSV manifest mismatch. Missing {sorted(wanted - found)}; extra {sorted(found - wanted)}")
    tables, manifest = {}, {}
    for name, key in KEYS.items():
        filename = name + ".csv"
        raw = (directory / filename).read_bytes()
        reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        columns = reader.fieldnames or []
        if key not in columns or "" in columns or len(columns) != len(set(columns)):
            raise ValueError(f"{filename}: missing primary key or repeated/empty header")
        rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise ValueError(f"{filename}: CSV row width differs from header")
        counts = Counter(row[key] for row in rows)
        duplicates = sum(n - 1 for n in counts.values())
        blanks = sum(n for value, n in counts.items() if not value.strip())
        if duplicates or blanks:
            raise ValueError(f"{filename}: {duplicates} duplicate and {blanks} blank primary keys")
        tables[name] = {row[key]: row for row in rows}
        manifest[filename] = {
            "rows": len(rows), "key": key, "unique_keys": len(counts), "sha256": sha256(raw).hexdigest(),
            "columns": columns,
            "dates": {col: date_profile([row[col] for row in rows]) for col in columns
                      if col.endswith("Date") or col == "ETA"},
        }
    fingerprint = "".join(f"{name}:{row['sha256']}\n" for name, row in sorted(manifest.items()))
    return tables, manifest, sha256(fingerprint.encode("ascii")).hexdigest()


def reference_audit(tables):
    dimensions = {
        "BOM": {"ProductId": "products", "ItemId": "products"},
        "customers": {"PrimaryLocation": "locations"},
        "suppliers": {"PrimaryLocation": "locations"},
        "demandPlan": {"Product": "products", "Location": "locations"},
        "inventoryThresholds": {"ProductId": "products", "LocationId": "locations"},
        "productInventory": {"ProductId": "products", "LocationId": "locations"},
    }
    for order, ship, party, entity in (
        ("purchase", "supply", "SupplierId", "suppliers"), ("sales", "sales", "CustomerId", "customers"),
    ):
        dimensions[order + "Orders"] = {party: entity, "ShipTo": "locations"}
        dimensions[order + "OrderLines"] = {"OrderId": order + "Orders", "ProductId": "products"}
        dimensions[ship + "Shipments"] = {
            party: entity, "OriginId": "locations", "DestinationId": "locations", "CarrierID": "carriers",
        }
        dimensions[ship + "ShipmentLines"] = {
            "ShipmentId": ship + "Shipments", "OrderId": order + "Orders",
            "OrderLineId": order + "OrderLines", "ProductId": "products",
        }
    return {
        f"{table}.{column} -> {parent}": sum(row[column] not in tables[parent] for row in tables[table].values())
        for table, fields in dimensions.items() for column, parent in fields.items()
    }


def shipment_dates(shipments):
    status_dates = defaultdict(Counter)
    tests = Counter({key: 0 for key in (
        "delivered_without_delivery_date", "other_status_with_delivery_date", "delivery_after_snapshot",
        "delivery_before_ship", "delivery_without_ship_date", "ship_after_snapshot",
        "eta_due_without_delivery_date", "delivery_after_requested", "delivery_after_committed",
    )})
    for row in shipments.values():
        status, arrival = row["Status"], timestamp(row["DeliveryDate"])
        shipped, eta = timestamp(row["ShipDate"]), day(row["ETA"])
        requested, committed = day(row["RequestedDeliveryDate"]), day(row["CommittedDeliveryDate"])
        arrived = arrival.date() if arrival else None
        date_state = "missing" if arrived is None else "after_snapshot" if arrived > AS_OF else "by_snapshot"
        status_dates[status][date_state] += 1
        tests.update({
            "delivered_without_delivery_date": status == "Delivered" and arrival is None,
            "other_status_with_delivery_date": status != "Delivered" and arrival is not None,
            "delivery_after_snapshot": bool(arrived and arrived > AS_OF),
            "delivery_before_ship": bool(arrival and shipped and arrival < shipped),
            "delivery_without_ship_date": bool(arrival and not shipped),
            "ship_after_snapshot": bool(shipped and shipped.date() > AS_OF),
            "eta_due_without_delivery_date": bool(eta and eta <= AS_OF and not arrival),
            "delivery_after_requested": bool(arrived and requested and arrived > requested),
            "delivery_after_committed": bool(arrived and committed and arrived > committed),
        })
    return {"status_vs_delivery_date": status_dates, **tests}


def link_shipments(tables, order_type, shipment_type, party_field):
    orders = tables[order_type + "Orders"]
    lines = tables[order_type + "OrderLines"]
    shipments = tables[shipment_type + "Shipments"]
    trip_lines = tables[shipment_type + "ShipmentLines"]
    by_order, by_order_line, by_shipment = defaultdict(set), defaultdict(set), defaultdict(set)
    order_line_keys = Counter((r["OrderId"], r["lineNumber"]) for r in lines.values())
    shipment_line_keys = Counter((r["ShipmentId"], r["lineNumber"]) for r in trip_lines.values())
    linked_pairs = Counter((r["ShipmentId"], r["OrderLineId"]) for r in trip_lines.values())
    issues = Counter({key: 0 for key in (
        "orphan_shipments", "orphan_orders", "orphan_order_lines", "wrong_order_line_owner",
        "wrong_order_line_number", "wrong_sku", "wrong_uom", "wrong_party", "wrong_destination",
        "ambiguous_composite_key", "negative_quantity", "zero_quantity",
        "shipment_requested_date_differs_from_order", "ship_day_before_placement",
    )})
    linked = []
    invalid = 0
    for trip in trip_lines.values():
        ship_id, order_id, line_id = trip["ShipmentId"], trip["OrderId"], trip["OrderLineId"]
        shipment, order, line = shipments.get(ship_id), orders.get(order_id), lines.get(line_id)
        issues.update({"orphan_shipments": shipment is None, "orphan_orders": order is None,
                       "orphan_order_lines": line is None})
        if shipment is None or order is None or line is None:
            invalid += 1
            continue
        units = quantity(trip["Quantity"])
        ambiguous = (order_line_keys[(line["OrderId"], line["lineNumber"])] != 1
                     or shipment_line_keys[(ship_id, trip["lineNumber"])] != 1
                     or linked_pairs[(ship_id, line_id)] != 1)
        placed, shipped = day(order["PlacedDate"]), day(shipment["ShipDate"])
        wrong = {
            "wrong_order_line_owner": line["OrderId"] != order_id,
            "wrong_order_line_number": line["lineNumber"] != trip["OrderLineNumber"],
            "wrong_sku": line["ProductId"] != trip["ProductId"],
            "wrong_uom": line["UoM"] != trip["UoM"],
            "wrong_party": order[party_field] != shipment[party_field],
            "wrong_destination": order["ShipTo"] != shipment["DestinationId"],
            "ambiguous_composite_key": ambiguous,
            "negative_quantity": units < 0,
            "ship_day_before_placement": bool(placed and shipped and shipped < placed),
        }
        issues.update(wrong)
        issues["zero_quantity"] += units == 0
        issues["shipment_requested_date_differs_from_order"] += (
            day(shipment["RequestedDeliveryDate"]) != day(order["RequestedDeliveryDate"])
        )
        if any(wrong.values()):
            invalid += 1
            continue
        by_order[order_id].add(ship_id)
        by_order_line[line_id].add(ship_id)
        by_shipment[ship_id].add(order_id)
        linked.append((trip, shipment))
    return linked, {
        "join": "ShipmentLine.ShipmentId -> shipment ID; OrderLineId -> line ID; verify order, line number, SKU, UoM, party and destination",
        "usable_line_links": len(linked),
        "quarantined_shipment_lines": invalid,
        "checks_by_shipment_line": issues,
        "repeated_order_line_composites": sum(n > 1 for n in order_line_keys.values()),
        "repeated_shipment_line_composites": sum(n > 1 for n in shipment_line_keys.values()),
        "repeated_shipment_order_line_pairs": sum(n > 1 for n in linked_pairs.values()),
        "orders_without_order_lines": len(orders.keys() - {row["OrderId"] for row in lines.values()}),
        "orders_without_linked_shipments": len(orders.keys() - by_order.keys()),
        "shipments_without_linked_orders": len(shipments.keys() - by_shipment.keys()),
        "shipments_per_linked_order_counts": Counter(map(len, by_order.values())),
        "shipments_per_linked_order_line_counts": Counter(map(len, by_order_line.values())),
        "orders_per_linked_shipment_counts": Counter(map(len, by_shipment.values())),
        "requested_delivery_before_requested_ship": sum(
            bool(d and s and d < s)
            for row in orders.values()
            for d, s in [(day(row["RequestedDeliveryDate"]), day(row["RequestShipDate"]))]
        ),
        **shipment_dates(shipments),
    }


def fill_time(units, receipts):
    total = Decimal(0)
    for actual, delivered in sorted(receipts):
        total += delivered
        if total >= units:
            return actual
    return None


def add_order(counts, target, complete, any_receipt):
    if target is None:
        counts["no_verifiable_target"] += 1
    elif target > AS_OF:
        counts["not_due_full" if complete else "not_due_open"] += 1
    elif complete:
        counts["due_on_time_full" if complete.date() <= target else "due_late_full"] += 1
    else:
        counts["due_open_partial" if any_receipt else "due_open_zero_received"] += 1


def rate(counts):
    tags = ("due_on_time_full", "due_late_full", "due_open_partial", "due_open_zero_received",
            "not_due_full", "not_due_open", "no_verifiable_target")
    numerator = counts["due_on_time_full"]
    due = sum(counts[k] for k in tags[:4])
    return {**{k: counts[k] for k in tags}, "due_total": due,
            "due_on_time_pct": round(100 * numerator / due, 6) if due else None}


def supplier_baseline(tables, links):
    receipts, shipments, order_lines = defaultdict(list), defaultdict(dict), defaultdict(list)
    for line in tables["purchaseOrderLines"].values():
        order_lines[line["OrderId"]].append(line)
    for link, ship in links:
        shipped, actual = timestamp(ship["ShipDate"]), timestamp(ship["DeliveryDate"])
        if shipped and shipped.date() <= AS_OF:
            shipments[link["OrderId"]][ship["ID"]] = ship
        units = quantity(link["Quantity"])
        if ship["Status"] == "Delivered" and units > 0 and shipped and actual and shipped <= actual and actual.date() <= AS_OF:
            receipts[link["OrderLineId"]].append((actual, units))
    by_request, by_commit, quantities = defaultdict(Counter), defaultdict(Counter), Counter()
    statuses, due_statuses, excluded = defaultdict(Counter), defaultdict(Counter), Counter()
    has_commit, commit_diff, mixed_commit, first_receipt_traps = 0, 0, 0, 0
    witness = None
    for order_id, row in sorted(tables["purchaseOrders"].items()):
        placed, target = day(row["PlacedDate"]), day(row["RequestedDeliveryDate"])
        party, lines = row["SupplierId"], order_lines[order_id]
        if not placed or not START <= placed <= AS_OF:
            excluded["placed_outside_snapshot_cohort_or_missing"] += 1
            continue
        if (party not in tables["suppliers"] or row["ShipTo"] not in tables["locations"] or
                row["Status"] not in {"Open", "Closed", "FullShip", "PartialShip"} or not lines or
                any(r["Status"] != "Active" or r["ProductId"] not in tables["products"]
                    or quantity(r["Quantity"]) <= 0 for r in lines)):
            excluded["unmodeled_status_or_order_line"] += 1
            continue
        seen, fills = [], []
        for line in lines:
            ordered, arrivals = quantity(line["Quantity"]), receipts[line["ID"]]
            seen.extend(t for t, _ in arrivals)
            fills.append(fill_time(ordered, arrivals))
            received = sum(q for _, q in arrivals)
            quantities["zero" if not received else "partial" if received < ordered else
                       "exact" if received == ordered else "over"] += 1
        complete = max(fills) if all(fills) else None
        receipt_state = "full" if complete else "partial" if seen else "zero_received"
        statuses[row["Status"]][receipt_state] += 1
        if target and target <= AS_OF:
            due_statuses[row["Status"]][receipt_state] += 1
        add_order(by_request[party], target, complete, bool(seen))

        order_shipments = shipments[order_id]
        commit_dates = {day(s["CommittedDeliveryDate"]) for s in order_shipments.values()}
        commit = next(iter(commit_dates)) if len(commit_dates) == 1 and None not in commit_dates else None
        has_commit += commit is not None
        commit_diff += commit is not None and commit != target
        mixed_commit += len(commit_dates - {None}) > 1
        add_order(by_commit[party], commit, complete, bool(seen))

        if complete and target and min(seen).date() <= target < complete.date():
            first_receipt_traps += 1
            if witness is None:
                witness = {
                    "purchase_order_id": order_id, "supplier_id": party, "requested_day": target.isoformat(),
                    "first_receipt": min(seen).isoformat(), "all_lines_complete": complete.isoformat(),
                    "shipment_ids": sorted(order_shipments), "order_line_ids": sorted(r["ID"] for r in lines),
                }
    return {
        "scope": "POs placed 2026-11-20 through end of 2026-12-11, inclusive. Use dates as written in the CSV.",
        "definition": "One vote per PO. Sum positive, linked Delivered quantities stamped by the snapshot against each order line. The last line to reach its ordered quantity determines completion. Due, unfinished orders count in the denominator; orders with a future target are excluded from it.",
        "primary_target": "PO.RequestedDeliveryDate is a requested-day proxy, measured inclusively. The PO CSV has no original supplier promise or revisions.",
        "commit_sensitivity": "Use the common shipment CommittedDeliveryDate only when the already-shipped, linked headers all carry the same calendar day. This is the snapshot value, with unknown date of original commitment. Orders without a verifiable target are kept as a separate count.",
        "requested_totals": rate(sum(by_request.values(), Counter())),
        "committed_totals": rate(sum(by_commit.values(), Counter())),
        "by_supplier": {
            sid: {"name": meta["Name"], "requested": rate(by_request[sid]), "committed": rate(by_commit[sid])}
            for sid, meta in tables["suppliers"].items()
        },
        "order_status_vs_receipts": statuses,
        "requested_due_order_status_vs_receipts": due_statuses,
        "line_received_vs_ordered": {k: quantities[k] for k in ("zero", "partial", "exact", "over")},
        "excluded_orders_by_reason": excluded,
        "orders_with_unique_shipment_commit_day": has_commit,
        "orders_with_commit_day_different_from_requested": commit_diff,
        "orders_with_multiple_shipment_commit_days": mixed_commit,
        "orders_where_first_receipt_would_hide_late_completion": first_receipt_traps,
        "split_delivery_example": witness,
        "evidence_limit": "DeliveryDate plus Delivered is the strongest receipt evidence in these CSVs. ETA, ShipDate, and promised dates do not establish receipt. For operational history reconcile warehouse check-ins, original promise revisions and cancellation records.",
    }


def inventory_band(row):
    expiry = day(row["ExpirationDate"])
    if quantity(row["Quantity"]) <= 0:
        return "nonpositive"
    if expiry is None:
        return "missing_expiry"
    if expiry <= AS_OF:
        return "expired_or_expires_today"
    if expiry <= LAST_EXCLUDED_EXPIRY:
        return "within_21_days"
    return "eligible"


def lot_priority(row):
    return timestamp(row["ExpirationDate"]), row["id"]


def fefo_candidates(rows, sku, location):
    return sorted((row for row in rows if row["ProductId"] == sku and row["LocationId"] == location
                   and inventory_band(row) == "eligible"), key=lot_priority)


def lot(row):
    return {k: row[k] for k in ("id", "ProductId", "LocationId", "ExpirationDate", "UoM")} | {
        "Quantity": json_quantity(quantity(row["Quantity"])),
    }


def by_unit(rows):
    totals = defaultdict(Decimal)
    for row in rows:
        totals[row["UoM"]] += quantity(row["Quantity"])
    return {uom: json_quantity(total) for uom, total in totals.items()}


def verify_boundary_rules():
    base = {"ProductId": "SKU-X", "LocationId": "WH-X", "UoM": "Each"}
    def example(key, expiry, units, **extra):
        return base | {"id": key, "ExpirationDate": expiry, "Quantity": units} | extra
    examples = [
        example("before", "2026-12-10 23:59:59", "10"),
        example("today", "2026-12-11 23:59:59", "10"),
        example("day21", "2027-01-01 23:59:59", "10"),
        example("day22-a", "2027-01-02 00:00:00", "2"),
        example("day22-b", "2027-01-02 00:00:00", "2"),
        example("day22-c", "2027-01-02 00:00:00", "7"),
        example("zero", "2027-01-02 00:00:00", "0"),
        example("negative", "2027-01-02 00:00:00", "-1"),
        example("other", "2027-01-02 00:00:00", "1", LocationId="WH-Y"),
        example("other-sku", "2027-01-02 00:00:00", "1", ProductId="SKU-Y"),
    ]
    expected = ["day22-a", "day22-b", "day22-c"]
    actual = [r["id"] for r in fefo_candidates(reversed(examples), "SKU-X", "WH-X")]
    if actual != expected:
        raise ValueError(f"Synthetic FEFO boundary regression: {actual} != {expected}")
    first, second = datetime(2026, 12, 10), datetime(2026, 12, 11)
    if fill_time(5, [(second, 2), (first, 3)]) != second or fill_time(5, [(first, 3)]) is not None:
        raise ValueError("Synthetic split-receipt regression")
    return {
        "synthetic_fefo": "Day 21 at 23:59:59 is excluded; day 22 at midnight qualifies. Exact expiry ties with equal or different quantities resolve by ID; zero, negative and different SKU/location rows are rejected.",
        "synthetic_fefo_sorted_ids": actual,
        "synthetic_split_receipt": "3 of 5 units on Dec 10 stays open; another 2 on Dec 11 completes on Dec 11.",
    }


def inventory_baseline(tables):
    rows = list(tables["productInventory"].values())
    groups = defaultdict(list)
    for row in rows:
        groups[(row["ProductId"], row["LocationId"])].append(row)
    bands = {k: [] for k in (
        "nonpositive", "missing_expiry", "expired_or_expires_today", "within_21_days",
        "eligible", "unknown_sku_or_inactive_location",
    )}
    results, same_day_pairs = [], []
    for (sku, location), stock in sorted(groups.items()):
        known_active = sku in tables["products"] and tables["locations"].get(location, {}).get("Status") == "Active"
        for row in stock:
            bands[inventory_band(row) if known_active else "unknown_sku_or_inactive_location"].append(row)
        eligible = fefo_candidates(stock, sku, location) if known_active else []
        results.append({"sku": sku, "location": location, "eligible_lots": len(eligible),
                        "eligible_quantity_by_uom": by_unit(eligible), "next_lot": lot(eligible[0]) if eligible else None})
        if len(eligible) >= 2 and day(eligible[0]["ExpirationDate"]) == day(eligible[1]["ExpirationDate"]):
            same_day_pairs.append([lot(r) for r in eligible[:2]])
    threshold_pairs = Counter((r["ProductId"], r["LocationId"]) for r in tables["inventoryThresholds"].values())
    return {
        "rule": "Per SKU and active location, positive quantity only. Expiration calendar day must be strictly after snapshot + 21 days. Sort by full expiry timestamp then inventory ID ascending.",
        "quantity_scope": "Quantity is sample on-hand stock. The CSV has no reservation or physical lot number fields. Returning the next lot does not allocate an order.",
        "last_excluded_day": LAST_EXCLUDED_EXPIRY.isoformat(),
        "first_eligible_day": (LAST_EXCLUDED_EXPIRY + timedelta(days=1)).isoformat(),
        "on_hand_total_by_uom": by_unit(rows),
        "bands": {name: {"lots": len(stock), "quantity_by_uom": by_unit(stock)} for name, stock in bands.items()},
        "repeated_inventory_threshold_sku_location_keys": sum(n > 1 for n in threshold_pairs.values()),
        "by_sku_location": results,
        "observed_cutoff_lots": {
            f"T+{offset}": [lot(r) for r in sorted(rows, key=lambda r: r["id"])
                            if day(r["ExpirationDate"]) == AS_OF + timedelta(days=offset)]
            for offset in (21, 22)
        },
        "observed_first_two_same_expiry_day": same_day_pairs,
    }


def weather_contract(tables, manifest):
    warehouse = tables["locations"]["LOC-WARE-001"]
    lat, lon = (part.strip() for part in warehouse["Coordinates"].split(","))
    weather_fields = [f"{file}.{field}" for file, info in manifest.items() for field in info["columns"]
                      if re.search(r"humid|relative.?moisture|dew.?point", field, re.I)]
    return {
        "sample_weather_fields": weather_fields,
        "warehouse": {"id": warehouse["ID"], "city": warehouse["City"], "state": warehouse["State"],
                      "country": warehouse["Country"], "latitude": lat, "longitude": lon},
        "shared_input": ["location_id", "run_mode", "kind", "source_id", "source_record_id",
                         "available_at_utc", "relative_humidity_pct"],
        "units_and_clock": "Percent from 0 to 100, not a fraction. All weather timestamps carry UTC offsets. Replay may only consume an input whose recorded availability is at or before the replay clock.",
        "replay": "run_mode=replay, kind=synthetic_fixture for deterministic local tests. A replay of archived observations keeps their observation provenance. Replay cannot create a live issue.",
        "observations": "kind=outdoor_observation, observed_at_utc and source link required. Observed time cannot be later than the evaluation time. Outdoor station data is a proxy for exposure.",
        "forecasts": "kind=outdoor_forecast, issued_at_utc and valid_from_utc/valid_to_utc and source link required. Issue and availability times gate the forecast. A forecast's valid time does not make it a historical observation.",
        "next_validation": "Use the isolated test clock for reproducible issues; validate live alerts independently with source, observation or forecast age, a configurable threshold and duplicate suppression. Measured indoor humidity requires a separate indoor sensor feed.",
    }


def audit(directory):
    tables, manifest, fingerprint = load_dataset(directory)
    supply_links, supply_audit = link_shipments(tables, "purchase", "supply", "SupplierId")
    _, sales_audit = link_shipments(tables, "sales", "sales", "CustomerId")
    return {
        "source": {
            "repository": "https://github.com/isc-chlangle/sc-developer-contest-setup",
            "template_commit": TEMPLATE, "source_subdirectory": "dataset",
            "csv_fingerprint": fingerprint, "matches_pinned_sample_bytes": fingerprint == SAMPLE_HASH,
            "fingerprint_recipe": "SHA-256 of sorted filename:sha256 lines, each terminated by LF.",
            "contest_scope": "December 1 administrator clarification supplied for this preflight. Cover supplier timing, FEFO and humidity. The dashboard can bring the three together.",
        },
        "snapshot_day": AS_OF.isoformat(),
        "clock": "Scenario snapshot through the end of its calendar day. CSV dates have no timezone. The sample's planning horizon does not bound lot expirations.",
        "csv_files": len(manifest), "csv_rows": sum(item["rows"] for item in manifest.values()), "files": manifest,
        "dimension_and_parent_orphans": reference_audit(tables),
        "shipment_join_audit": {"supply": supply_audit, "sales": sales_audit},
        "supplier_delivery": supplier_baseline(tables, supply_links),
        "fefo": inventory_baseline(tables),
        "humidity": weather_contract(tables, manifest),
        "boundary_checks": verify_boundary_rules(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="Directory containing the 17 official sample CSV files")
    args = parser.parse_args()
    try:
        result = audit(args.dataset)
    except (OSError, ValueError, KeyError, InvalidOperation, csv.Error) as exc:
        parser.exit(1, f"Audit failed: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
