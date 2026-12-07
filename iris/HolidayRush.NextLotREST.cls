Include %occStatus

Class HolidayRush.NextLotREST Extends %CSP.REST
{
Parameter UseSession = 0;

XData UrlMap [ XMLNamespace = "http://www.intersystems.com/urlmap" ]
{
<Routes>
    <Route Url="/next-lot" Method="GET" Call="GetNextLot"/>
    <Route Url="/dashboard" Method="GET" Call="GetDashboard"/>
    <Route Url="/overview" Method="GET" Call="GetOverview"/>
</Routes>
}

/// Run once from SC as an IRIS administrator after defining the web access resource.
ClassMethod Install() As %Status
{
    If $Namespace'="SC" Quit $$$ERROR($$$GeneralError, "Install from the SC namespace")
    New $Namespace
    Set $Namespace="%SYS"
    Set path="/holiday-rush"
    If ##class(Security.Applications).Exists(path) {
        Quit $$$ERROR($$$GeneralError, "/holiday-rush already exists; inspect it in the Management Portal")
    }
    Set properties("NameSpace")="SC"
    Set properties("DispatchClass")="HolidayRush.NextLotREST"
    Set properties("Description")="Holiday Rush warehouse dashboard and inventory"
    Set properties("AutheEnabled")=32  // IRIS Password authentication
    Set properties("Resource")="HolidayRushNextLot"
    Set properties("Enabled")=1
    Quit ##class(Security.Applications).Create(path,.properties)
}

ClassMethod GetDashboard() As %Status
{
    Quit ##class(HolidayRush.WarehouseDashboard).Page()
}

ClassMethod GetOverview() As %Status
{
    Quit ##class(HolidayRush.WarehouseDashboard).Overview()
}

ClassMethod GetNextLot() As %Status
{
    Set sku=..QueryParameter("sku")
    Set location=..QueryParameter("location")
    Set asOf=..QueryParameter("asOf")
    Set cutoff=..FirstAllowedTimestamp(asOf)
    If ('..ValidIdentifier(sku))!('..ValidIdentifier(location))!(cutoff="") {
        Quit ..Reply("400 Bad Request",{"error":"invalid_parameters","message":"Provide one sku, location, and asOf (YYYY-MM-DD)."})
    }

    Try {
        Set body=..FindLot(sku,location,asOf,cutoff,.httpStatus)
    } Catch exception {
        Set httpStatus="500 Internal Server Error"
        Set body=..QueryError()
    }
    Quit ..Reply(httpStatus,body)
}

ClassMethod QueryParameter(name As %String) As %String [ Private ]
{
    If $Data(%request.Data(name,2)) Quit ""
    Quit $Get(%request.Data(name,1))
}

ClassMethod ValidIdentifier(value As %String) As %Boolean [ Private ]
{
    Set length=$Length(value)
    If (length<1)!(length>64) Quit 0
    Set alphanumeric="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    If '$Find(alphanumeric,$Extract(value,1)) Quit 0
    Set allowed=alphanumeric_"-_.", valid=1
    For pos=2:1:length {
        If '$Find(allowed,$Extract(value,pos)) {
            Set valid=0
            Quit
        }
    }
    Quit valid
}

/// Use the business calendar. All of T+21 is excluded.
ClassMethod FirstAllowedTimestamp(asOf As %String) As %String [ Private ]
{
    If asOf'?4N1"-"2N1"-"2N Quit ""
    Set firstAllowed=""
    Try {
        Set day=$ZDateH(asOf,3)
        If $ZDate(day,3)=asOf {
            Set firstAllowed=$ZDate(day+22,3)
        }
    } Catch exception {
        Set firstAllowed=""
    }
    If firstAllowed'?4N1"-"2N1"-"2N Quit ""
    Quit firstAllowed_" 00:00:00"
}

ClassMethod FindLot(sku As %String, location As %String, asOf As %String, cutoff As %String, Output httpStatus As %String) As %DynamicObject [ Private ]
{
    Set httpStatus="500 Internal Server Error"
    Set statement=##class(%SQL.Statement).%New()
    Set sql="SELECT TOP 1 uid,CAST(expirationDate AS VARCHAR(19)),quantity,quantityUom FROM SC_Data.ProductInventory WHERE productId=? AND siteLocationId=? AND quantity>0 AND expirationDate>=CAST(? AS TIMESTAMP) ORDER BY expirationDate,uid"
    Set status=statement.%Prepare(sql)
    If $$$ISERR(status) Quit ..QueryError()

    Set result=statement.%Execute(sku,location,cutoff)
    If '$IsObject(result) Quit ..QueryError()
    Set sqlCode=result.%SQLCODE, found=0
    If sqlCode=0 {
        Set found=result.%Next()
        Set sqlCode=result.%SQLCODE
    }
    If 'found {
        If (sqlCode'=0)&(sqlCode'=100) Quit ..QueryError()
        Set httpStatus="404 Not Found"
        Quit {"error":"no_eligible_lot"}
    }
    If sqlCode'=0 Quit ..QueryError()

    Set body=##class(%DynamicObject).%New()
    Do body.%Set("sku",sku,"string")
    Do body.%Set("location",location,"string")
    Do body.%Set("asOf",asOf,"string")
    Do body.%Set("lotId",result.%GetData(1),"string")
    Do body.%Set("expiresAt",result.%GetData(2),"string")
    Do body.%Set("quantity",result.%GetData(3),"number")
    Do body.%Set("unit",result.%GetData(4),"string")
    Set httpStatus="200 OK"
    Quit body
}

ClassMethod QueryError() As %DynamicObject [ Private ]
{
    Quit {"error":"inventory_query_failed"}
}

ClassMethod Reply(httpStatus As %String, body As %DynamicObject) As %Status [ Private ]
{
    Set %response.Status=httpStatus
    Set %response.ContentType="application/json"
    Write body.%ToJSON()
    Quit $$$OK
}
}
