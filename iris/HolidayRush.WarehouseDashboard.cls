Include %occStatus

Class HolidayRush.WarehouseDashboard
{
Parameter PageFile = "/tmp/holiday-rush-warehouse.html";
Parameter DefaultLocation = "LOC-WARE-001";

ClassMethod Page() As %Status
{
    Set page="", ready=0
    Try {
        Set stream=##class(%Stream.FileCharacter).%New()
        Set stream.TranslateTable="UTF8"
        Set sc=stream.LinkToFile(..#PageFile)
        If $$$ISERR(sc) Throw ##class(%Exception.StatusException).CreateFromStatus(sc)
        While 'stream.AtEnd {
            Set chunk=stream.Read(8192,.sc)
            If $$$ISERR(sc) Throw ##class(%Exception.StatusException).CreateFromStatus(sc)
            If chunk="" Quit
            Set page=page_chunk
        }
        Set ready=stream.AtEnd&(page'="")
    } Catch exception {
        Set ready=0
    }
    Do ..SetHeaders()
    If 'ready {
        Set %response.Status="503 Service Unavailable", %response.ContentType="text/plain"
        Write "Warehouse dashboard is unavailable."
        Quit $$$OK
    }
    Set %response.ContentType="text/html"
    Do %response.SetHeader("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
    Write page
    Quit $$$OK
}

ClassMethod Overview() As %Status
{
    Set location=$Get(%request.Data("location",1),..#DefaultLocation)
    If $Data(%request.Data("location",2))!('..ValidLocation(location)) {
        Quit ..Reply("400 Bad Request",{"error":"invalid_location"})
    }
    Try {
        Set supplier=..SupplierDelivery()
    } Catch exception {
        Set supplier={"state":"unavailable"}
    }
    Try {
        Set humidity=..Humidity(location)
    } Catch exception {
        Set humidity={"state":"unavailable"}
    }
    Set body=##class(%DynamicObject).%New()
    Do body.%Set("location",location,"string"),body.%Set("supplierDelivery",supplier),body.%Set("humidity",humidity)
    Set httpStatus="200 OK"
    If (supplier.%Get("state")="unavailable")&(humidity.%Get("state")="unavailable") Set httpStatus="503 Service Unavailable"
    Quit ..Reply(httpStatus,body)
}

ClassMethod SupplierDelivery() As %DynamicObject [ Private ]
{
    // Group supplier names by UID before the join so duplicate dimension rows cannot multiply the facts.
    Set sql="SELECT f.SnapshotDate,f.CohortStart,f.SupplierId,s.SupplierName"
    Set sql=sql_",SUM(f.CommittedDue),SUM(f.CommittedOnTime)"
    Set sql=sql_",SUM(CASE WHEN f.CommittedBucket='late' THEN 1 ELSE 0 END)"
    Set sql=sql_",SUM(CASE WHEN f.CommittedBucket='incomplete' THEN 1 ELSE 0 END)"
    Set sql=sql_",SUM(CASE WHEN f.CommittedBucket IN ('unknown','conflicting') THEN 1 ELSE 0 END)"
    Set sql=sql_",SUM(f.RequestedDue),SUM(f.RequestedOnTime)"
    Set sql=sql_",SUM(CASE WHEN f.RequestedBucket='late' THEN 1 ELSE 0 END)"
    Set sql=sql_",SUM(CASE WHEN f.RequestedBucket='incomplete' THEN 1 ELSE 0 END)"
    Set sql=sql_",SUM(CASE WHEN f.RequestedBucket IN ('unknown','conflicting') THEN 1 ELSE 0 END)"
    Set sql=sql_" FROM HolidayRush.SupplierDeliveryFact f"
    Set sql=sql_" LEFT JOIN (SELECT uid,MIN(name) AS SupplierName FROM SC_Data.Supplier GROUP BY uid) s ON s.uid=f.SupplierId"
    Set sql=sql_" GROUP BY f.SnapshotDate,f.CohortStart,f.SupplierId,s.SupplierName ORDER BY f.SupplierId"
    Set result=..SelectRows(sql), suppliers=##class(%DynamicArray).%New(), snapshot="", cohort="", mixed=0
    While result.%Next() {
        If snapshot="" Set snapshot=result.%GetData(1), cohort=result.%GetData(2)
        If (snapshot'=result.%GetData(1))!(cohort'=result.%GetData(2)) {
            Set mixed=1
            Quit
        }
        Set id=result.%GetData(3), name=result.%GetData(4), row=##class(%DynamicObject).%New()
        Do row.%Set("supplierId",id,"string"),row.%Set("name",name,"string")
        Set col=5
        For basis="committed","requested" {
            Set due=+result.%GetData(col), onTime=+result.%GetData(col+1), late=+result.%GetData(col+2)
            Set incomplete=+result.%GetData(col+3), unavailable=+result.%GetData(col+4), col=col+5
            Set tally(basis,"due")=$Get(tally(basis,"due"))+due, tally(basis,"onTime")=$Get(tally(basis,"onTime"))+onTime
            Set tally(basis,"late")=$Get(tally(basis,"late"))+late, tally(basis,"incomplete")=$Get(tally(basis,"incomplete"))+incomplete
            Set tally(basis,"unavailable")=$Get(tally(basis,"unavailable"))+unavailable
            Do row.%Set(basis,..Metrics(due,onTime,late,incomplete,unavailable))
        }
        Do suppliers.%Push(row)
    }
    Do ..CheckResult(result)
    If mixed Quit {"state":"unavailable"}

    Set body=##class(%DynamicObject).%New(), totals=##class(%DynamicObject).%New()
    For basis="committed","requested" {
        Do totals.%Set(basis,..Metrics(+$Get(tally(basis,"due")),+$Get(tally(basis,"onTime")),+$Get(tally(basis,"late")),+$Get(tally(basis,"incomplete")),+$Get(tally(basis,"unavailable"))))
    }
    Do body.%Set("suppliers",suppliers),body.%Set("totals",totals)
    If suppliers.%Size() {
        Do body.%Set("state","ready"),body.%Set("snapshotDate",snapshot,"string"),body.%Set("cohortStart",cohort,"string")
    } Else {
        Do body.%Set("state","empty"),body.%Set("snapshotDate","","null"),body.%Set("cohortStart","","null")
    }
    Quit body
}

ClassMethod Metrics(due As %Integer, onTime As %Integer, late As %Integer, incomplete As %Integer, unavailable As %Integer) As %DynamicObject [ Private ]
{
    Set metric=##class(%DynamicObject).%New()
    Do metric.%Set("due",due,"number"),metric.%Set("onTime",onTime,"number"),metric.%Set("late",late,"number")
    Do metric.%Set("incomplete",incomplete,"number"),metric.%Set("dateUnavailable",unavailable,"number")
    If due {
        Do metric.%Set("onTimePct",$FNumber(100*onTime/due,"",6),"number")
    } Else {
        Do metric.%Set("onTimePct","","null")
    }
    Quit metric
}

ClassMethod Humidity(location As %String) As %DynamicObject [ Private ]
{
    Set sql="SELECT TOP 10 uid,status,issueData FROM SC_Data.Issue"
    Set sql=sql_" WHERE impactedObjectId=? AND impactedObjectType='Location' AND source='NWS' AND issueCategory='WarehouseHumidity'"
    Set sql=sql_" ORDER BY recordCreatedTime DESC,uid DESC"
    Set result=..SelectRows(sql,location), alerts=##class(%DynamicArray).%New()
    While result.%Next() {
        Set alert=##class(%DynamicObject).%New()
        Do alert.%Set("uid",result.%GetData(1),"string"),alert.%Set("status",result.%GetData(2),"string")
        Do alert.%Set("evidence",..HumidityEvidence(result.%GetData(3)))
        Do alerts.%Push(alert)
    }
    Do ..CheckResult(result)
    Set body=##class(%DynamicObject).%New()
    Do body.%Set("state",$Select(alerts.%Size():"ready",1:"empty")),body.%Set("alerts",alerts)
    Quit body
}

ClassMethod HumidityEvidence(raw As %String) As %DynamicObject [ Private ]
{
    Set evidence={"state":"unavailable","mode":"unknown"}
    Try {
        Set data=##class(%DynamicObject).%FromJSON(raw), mode=data.%Get("mode")
        If mode="archived_forecast_replay" {
            Do evidence.%Set("mode",mode)
        } ElseIf mode="live_forecast" {
            Do evidence.%Set("mode",mode)
        } ElseIf data.%Get("replayScope")="Isolated official SCO verification" {
            Do evidence.%Set("mode","archived_forecast_replay")
        }
        If (data.%Get("readingScope")="Outdoor forecast")&(data.%GetTypeOf("window")="array") {
            Set window=data.%Get("window")
            If (window.%Size()=2)&(window.%GetTypeOf(0)="string")&(window.%GetTypeOf(1)="string") {
                Do evidence.%Set("state","ready"),evidence.%Set("readingScope","Outdoor forecast")
                Do evidence.%Set("startsAt",window.%Get(0),"string"),evidence.%Set("endsAt",window.%Get(1),"string")
                If data.%GetTypeOf("providerUpdatedAt")="string" Do evidence.%Set("providerUpdatedAt",data.%Get("providerUpdatedAt"),"string")
                If data.%GetTypeOf("thresholdPct")="number" {
                    Set threshold=data.%Get("thresholdPct")
                    If (threshold'<0)&(threshold'>100) Do evidence.%Set("thresholdPct",threshold,"number")
                }
                If data.%GetTypeOf("hourlyOutdoorRelativeHumidityPct")="array" {
                    Set hours=data.%Get("hourlyOutdoorRelativeHumidityPct")
                    If (hours.%Size()=2)&(hours.%GetTypeOf(0)="number")&(hours.%GetTypeOf(1)="number") {
                        Set first=hours.%Get(0), second=hours.%Get(1)
                        If (first'<0)&(first'>100)&(second'<0)&(second'>100) Do evidence.%Set("peakPct",$Select(first>second:first,1:second),"number")
                    }
                } ElseIf data.%GetTypeOf("peakOutdoorRelativeHumidityPct")="number" {
                    Set peak=data.%Get("peakOutdoorRelativeHumidityPct")
                    If (peak'<0)&(peak'>100) Do evidence.%Set("peakPct",peak,"number")
                }
            }
        }
    } Catch exception {
        Do evidence.%Set("state","unavailable")
    }
    Quit evidence
}

ClassMethod ValidLocation(value As %String) As %Boolean [ Private ]
{
    If ($Length(value)<1)!($Length(value)>64) Quit 0
    Set alpha="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    Quit $Find(alpha,$Extract(value,1))&($Translate(value,alpha_"-_.","")="")
}

ClassMethod SelectRows(sql As %String, location As %String = "") As %SQL.StatementResult [ Private ]
{
    Set statement=##class(%SQL.Statement).%New(), sc=statement.%Prepare(sql)
    If $$$ISERR(sc) Throw ##class(%Exception.StatusException).CreateFromStatus(sc)
    If location="" {
        Set result=statement.%Execute()
    } Else {
        Set result=statement.%Execute(location)
    }
    Do ..CheckResult(result)
    Quit result
}

ClassMethod CheckResult(result As %SQL.StatementResult) [ Private ]
{
    If '$IsObject(result) Throw ##class(%Exception.StatusException).CreateFromStatus($$$ERROR($$$GeneralError,"Dashboard query returned no SQL result"))
    Set code=result.%SQLCODE
    If (code'=0)&(code'=100) Throw ##class(%Exception.StatusException).CreateFromStatus($$$ERROR($$$GeneralError,"Dashboard query failed"))
}

ClassMethod SetHeaders() [ Private ]
{
    Set %response.CharSet="utf-8"
    Do %response.SetHeader("Cache-Control","no-store")
    Do %response.SetHeader("X-Content-Type-Options","nosniff")
}

ClassMethod Reply(httpStatus As %String, body As %DynamicObject) As %Status [ Private ]
{
    Do ..SetHeaders()
    Set %response.Status=httpStatus, %response.ContentType="application/json"
    Write body.%ToJSON()
    Quit $$$OK
}
}
