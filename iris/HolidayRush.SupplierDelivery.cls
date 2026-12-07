Include %occStatus

Class HolidayRush.SupplierDelivery
{
Parameter SnapshotDate = "2026-12-11";
Parameter CohortStart = "2026-11-20";

/// One read-only fact per purchase order placed within the inclusive cohort.
ClassMethod Facts(asOf As %String = {..#SnapshotDate}, cohortStart As %String = {..#CohortStart}) As %DynamicArray
{
    Set asOfDay=..CalendarDay(asOf), startDay=..CalendarDay(cohortStart)
    If startDay>asOfDay Do ..Fail("Cohort start must not follow the snapshot")
    Set until=$ZDate(asOfDay+1,3)_" 00:00:00", since=cohortStart_" 00:00:00"
    Set sql="SELECT p.uid,p.supplierId,p.orderStatus,CAST(p.orderPlacedDate AS VARCHAR(19)),CAST(p.requestedDeliveryDate AS VARCHAR(19)),"
    Set sql=sql_"l.uid,l.quantity,l.status,sl.uid,sl.quantityShipped,s.uid,s.status,CAST(s.actualShipDate AS VARCHAR(19)),"
    Set sql=sql_"CAST(s.deliveredDateTime AS VARCHAR(19)),CAST(s.committedTimeOfArrival AS VARCHAR(19)) "
    Set sql=sql_"FROM SC_Data.PurchaseOrder p LEFT JOIN SC_Data.PurchaseOrderLine l ON l.purchaseOrderId=p.uid "
    Set sql=sql_"LEFT JOIN SC_Data.SupplyShipmentLine sl ON sl.purchaseOrderLineId=l.uid AND sl.purchaseOrderId=p.uid "
    Set sql=sql_"LEFT JOIN SC_Data.SupplyShipment s ON s.uid=sl.supplyShipmentId AND s.supplierId=p.supplierId "
    Set sql=sql_"AND sl.unitOfMeasure=l.unitOfMeasure AND sl.productId=l.productId "
    Set sql=sql_"AND s.destinationLocationId=p.shipToLocationId AND sl.purchaseOrderLineNumber=l.lineNumber "
    Set sql=sql_"WHERE p.orderPlacedDate>=CAST(? AS TIMESTAMP) AND p.orderPlacedDate<CAST(? AS TIMESTAMP)"
    Set statement=##class(%SQL.Statement).%New()
    Do ..CheckStatus(statement.%Prepare(sql))
    Set cursor=statement.%Execute(since,until)
    Do ..CheckCursor(cursor)
    While cursor.%Next() {
        Set orderId=cursor.%GetData(1)
        Set orders(orderId)=$ListBuild(cursor.%GetData(2),cursor.%GetData(3),$Extract(cursor.%GetData(4),1,10),$Extract(cursor.%GetData(5),1,10))
        Set lineId=cursor.%GetData(6)
        Continue:lineId=""
        Set lines(orderId,lineId)=$ListBuild(cursor.%GetData(7),cursor.%GetData(8))
        Continue:cursor.%GetData(9)=""
        Set shipmentId=cursor.%GetData(11), units=cursor.%GetData(10)
        Set shipAt=cursor.%GetData(13), shipDay=$Extract(shipAt,1,10)
        If (shipmentId="")!(shipDay="") {
            Set unresolved(orderId)=$Get(unresolved(orderId))+1
            Continue
        }
        Continue:shipDay]asOf
        Set shipStatus=$ZConvert(cursor.%GetData(12),"U")
        If ($List(orders(orderId),3)]shipDay)!(units="")!(units<0)!((shipStatus'="SHIPPED")&(shipStatus'="DELIVERED")) {
            Set unresolved(orderId)=$Get(unresolved(orderId))+1
            Continue
        }
        Set tripCount(orderId,lineId,shipmentId)=$Get(tripCount(orderId,lineId,shipmentId))+1
        Set trips(orderId,lineId,shipmentId)=$ListBuild(units,shipStatus,shipAt,cursor.%GetData(14),$Extract(cursor.%GetData(15),1,10))
    }
    Do ..CheckCursor(cursor)

    Set facts=##class(%DynamicArray).%New(), orderId=""
    For {
        Set orderId=$Order(orders(orderId))
        Quit:orderId=""
        Set order=orders(orderId), lineId="", lineCount=0, incomplete=0, completedAt="", hasReceipt=0
        Set invalidLines=0, unknownCommit=$Get(unresolved(orderId)), badLinks=unknownCommit, badDelivery=0
        Kill commitDays
        For {
            Set lineId=$Order(lines(orderId,lineId))
            Quit:lineId=""
            Set lineCount=lineCount+1
            Set line=lines(orderId,lineId), ordered=$List(line,1)
            If (ordered'>0)!($ZConvert($List(line,2),"U")'="ACTIVE") Set invalidLines=invalidLines+1
            Set shipmentId="", lineCompleted="", received=0
            Kill arrivals
            For {
                Set shipmentId=$Order(trips(orderId,lineId,shipmentId))
                Quit:shipmentId=""
                If tripCount(orderId,lineId,shipmentId)'=1 {
                    Set unknownCommit=unknownCommit+1, badLinks=badLinks+tripCount(orderId,lineId,shipmentId)
                    Continue
                }
                Set trip=trips(orderId,lineId,shipmentId), target=$List(trip,5)
                If target="" {
                    Set unknownCommit=unknownCommit+1
                } Else {
                    Set commitDays(target)=1
                }
                Set actual=$List(trip,4), shipAt=$List(trip,3), state=$List(trip,2)
                If state'="DELIVERED" {
                    If actual'="" Set badDelivery=badDelivery+1
                    Continue
                }
                If (actual="")!(shipAt]actual) {
                    Set badDelivery=badDelivery+1
                    Continue
                }
                Continue:$Extract(actual,1,10)]asOf
                Set units=$List(trip,1)
                Continue:units'>0
                Set arrivals(actual)=$Get(arrivals(actual))+units, hasReceipt=1
            }
            Set moment=""
            For {
                Set moment=$Order(arrivals(moment))
                Quit:moment=""
                Set received=received+arrivals(moment)
                If (received'<ordered),(ordered>0) {
                    Set lineCompleted=moment
                    Quit
                }
            }
            If lineCompleted="" {
                Set incomplete=incomplete+1
            } ElseIf lineCompleted]completedAt {
                Set completedAt=lineCompleted
            }
        }
        Set commitDate=$Order(commitDays("")), commitState="known"
        If commitDate="" {
            Set commitState="unknown"
        } ElseIf $Order(commitDays(commitDate))'="" {
            Set commitState="conflicting"
        } ElseIf unknownCommit {
            Set commitState="unknown"
        }
        If commitState'="known" Set commitDate=""
        Set orderState=$ZConvert($List(order,2),"U")
        Set eligibleStatuses="|OPEN|CLOSED|FULLSHIP|PARTIALSHIP|"
        Set scored=(lineCount>0)&(invalidLines=0)&($List(order,1)'="")&(eligibleStatuses[("|"_orderState_"|"))
        If incomplete!(lineCount=0)!('scored) Set completedAt=""
        Set requestDate=$List(order,4)
        Set fact=##class(%DynamicObject).%New()
        Do fact.%Set("asOf",asOf,"string"),fact.%Set("cohortStart",cohortStart,"string")
        Do fact.%Set("purchaseOrderId",orderId,"string"),fact.%Set("supplierId",$List(order,1),"string")
        Do fact.%Set("sourceStatus",$List(order,2),"string"),fact.%Set("placedDate",$List(order,3),"string")
        Do ..SetNullableDate(fact,"requestedDate",requestDate),..SetNullableDate(fact,"committedDate",commitDate)
        Do ..SetNullableDate(fact,"completedAt",completedAt)
        Do fact.%Set("commitmentState",commitState),fact.%Set("scored",scored,"number")
        Do fact.%Set("lineCount",lineCount,"number"),fact.%Set("incompleteLineCount",incomplete,"number")
        Do fact.%Set("hasConfirmedReceipt",hasReceipt,"number"),fact.%Set("unverifiedShipmentLinks",badLinks,"number")
        Do fact.%Set("shipmentStatusDateConflicts",badDelivery,"number")
        Do fact.%Set("checkedSkuMatch",1,"number"),fact.%Set("checkedDestinationMatch",1,"number")
        Do fact.%Set("checkedOrderLineNumberMatch",1,"number")
        Do fact.%Set("committedBucket",..Bucket(asOf,commitDate,completedAt,scored,commitState))
        Do fact.%Set("requestedBucket",..Bucket(asOf,requestDate,completedAt,scored,"known"))
        For scheme="committed","requested" {
            Set bucket=fact.%Get(scheme_"Bucket")
            Set isDue=(bucket="onTime")!(bucket="late")!(bucket="incomplete")
            Do fact.%Set(scheme_"Due",isDue,"number"),fact.%Set(scheme_"OnTime",bucket="onTime","number")
        }
        Do facts.%Push(fact)
    }
    Quit facts
}

ClassMethod KPI(asOf As %String = {..#SnapshotDate}, cohortStart As %String = {..#CohortStart}) As %DynamicObject
{
    Set facts=..Facts(asOf,cohortStart), vendors=##class(%DynamicArray).%New()
    For i=0:1:(facts.%Size()-1) {
        Set fact=facts.%Get(i), supplier=fact.%Get("supplierId")
        If supplier="" Set supplier="(unassigned)"
        Set group="supplier:"_supplier, suppliers(supplier)=1
        For scheme="committed","requested" {
            Set outcome=fact.%Get(scheme_"Bucket")
            Set tally(group,scheme,outcome)=$Get(tally(group,scheme,outcome))+1
            Set tally("total",scheme,outcome)=$Get(tally("total",scheme,outcome))+1
        }
    }
    Set supplier=""
    For {
        Set supplier=$Order(suppliers(supplier))
        Quit:supplier=""
        Set row=..Rollup(.tally,"supplier:"_supplier)
        Do row.%Set("supplierId",supplier,"string"),vendors.%Push(row)
    }
    Set output=##class(%DynamicObject).%New()
    Do output.%Set("asOf",asOf,"string"),output.%Set("cohortStart",cohortStart,"string")
    Do output.%Set("unit","purchase_order"),output.%Set("percentageUnit","percent")
    Do output.%Set("purchaseOrders",facts.%Size(),"number"),output.%Set("suppliers",vendors)
    Do output.%Set("total",..Rollup(.tally,"total"))
    Do output.%Set("commitmentSource","Same-order aggregate of verified shipped headers in the snapshot. Original promise and revision time are unavailable.")
    Quit output
}

ClassMethod Run(asOf As %String = {..#SnapshotDate}, cohortStart As %String = {..#CohortStart})
{
    Set report=..KPI(asOf,cohortStart)
    Write report.%ToJSON(),!
}

ClassMethod Bucket(asOf As %String, target As %String, completeAt As %String, scored As %Boolean, state As %String) As %String [ Private ]
{
    If 'scored Quit "excluded"
    If state="conflicting" Quit "conflicting"
    If target="" Quit "unknown"
    If target]asOf Quit "future"
    If completeAt="" Quit "incomplete"
    If $Extract(completeAt,1,10)]target Quit "late"
    Quit "onTime"
}

ClassMethod Rollup(ByRef tally, group As %String) As %DynamicObject [ Private ]
{
    Set row=##class(%DynamicObject).%New()
    For scheme="committed","requested" {
        Set onTime=$Get(tally(group,scheme,"onTime")), late=+$Get(tally(group,scheme,"late"))
        Set incomplete=+$Get(tally(group,scheme,"incomplete")), denominator=onTime+late+incomplete
        Set metrics=##class(%DynamicObject).%New()
        Do metrics.%Set("denominator",denominator,"number"),metrics.%Set("numerator",+onTime,"number")
        Do metrics.%Set("lateOrders",late,"number"),metrics.%Set("incompleteOrders",incomplete,"number")
        Do metrics.%Set("futureOrders",+$Get(tally(group,scheme,"future")),"number")
        Do metrics.%Set("unknownDateOrders",+$Get(tally(group,scheme,"unknown")),"number")
        Do metrics.%Set("conflictingDateOrders",+$Get(tally(group,scheme,"conflicting")),"number")
        Do metrics.%Set("excludedOrders",+$Get(tally(group,scheme,"excluded")),"number")
        If denominator {
            Do metrics.%Set("onTimePercent",$FNumber(100*onTime/denominator,"",6),"number")
        } Else {
            Do metrics.%Set("onTimePercent","","null")
        }
        Do row.%Set(scheme,metrics)
    }
    Quit row
}

ClassMethod SetNullableDate(row As %DynamicObject, key As %String, value As %String) [ Private ]
{
    If value="" {
        Do row.%Set(key,"","null")
    } Else {
        Do row.%Set(key,value,"string")
    }
}

ClassMethod CalendarDay(value As %String) As %Integer [ Private ]
{
    If value'?4N1"-"2N1"-"2N Do ..Fail("Specify calendar dates as YYYY-MM-DD")
    Set day=$ZDateH(value,3)
    If $ZDate(day,3)'=value Do ..Fail("Invalid calendar date")
    Quit day
}

ClassMethod CheckStatus(sc As %Status) [ Private ]
{
    If $$$ISERR(sc) Throw ##class(%Exception.StatusException).CreateFromStatus(sc)
}

ClassMethod CheckCursor(cursor) [ Private ]
{
    If '$IsObject(cursor) Do ..Fail("SQL returned no cursor")
    Set code=cursor.%SQLCODE
    If (code'=0)&(code'=100) Do ..Fail("SQLCODE "_code_" "_cursor.%Message)
}

ClassMethod Fail(message As %String) [ Private ]
{
    Throw ##class(%Exception.StatusException).CreateFromStatus($$$ERROR($$$GeneralError,message))
}
}
