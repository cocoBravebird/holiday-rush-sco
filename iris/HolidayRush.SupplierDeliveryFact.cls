Include %occStatus

/// The currently staged supplier delivery snapshot. One row per purchase order.
Class HolidayRush.SupplierDeliveryFact Extends %Persistent
{
Property SnapshotDate As %String(MAXLEN = 10) [ Required ];
Property CohortStart As %String(MAXLEN = 10) [ Required ];
Property PurchaseOrderId As %String(MAXLEN = 128) [ Required ];
Property SupplierId As %String(MAXLEN = 128) [ Required ];
Property CommittedBucket As %String(MAXLEN = 16) [ Required ];
Property RequestedBucket As %String(MAXLEN = 16) [ Required ];
Property CommittedDue As %Integer(MINVAL = 0, MAXVAL = 1) [ Required ];
Property CommittedOnTime As %Integer(MINVAL = 0, MAXVAL = 1) [ Required ];
Property RequestedDue As %Integer(MINVAL = 0, MAXVAL = 1) [ Required ];
Property RequestedOnTime As %Integer(MINVAL = 0, MAXVAL = 1) [ Required ];

Index OneRowPerOrder On PurchaseOrderId [ Unique ];

/// Replace the staged facts atomically. Run in SC after the source load commits.
ClassMethod Refresh(asOf As %String = "2026-12-11", cohortStart As %String = "2026-11-20") As %Status
{
    If $Namespace'="SC" Quit $$$ERROR($$$GeneralError,"Refresh from SC")
    If $TLevel Quit $$$ERROR($$$GeneralError,"Refresh requires a committed source load")
    Lock +^HolidayRushSupplierDeliveryStage:30
    If '$Test Quit $$$ERROR($$$GeneralError,"Supplier delivery refresh is busy")
    Set sc=$$$OK
    Try {
        Set facts=##class(HolidayRush.SupplierDelivery).Facts(asOf,cohortStart)
        TStart
        Do ..ClearStage()
        For i=0:1:(facts.%Size()-1) {
            Set item=facts.%Get(i)
            Set row=..%New()
            Set row.SnapshotDate=item.%Get("asOf"), row.CohortStart=item.%Get("cohortStart")
            Set row.PurchaseOrderId=item.%Get("purchaseOrderId"), row.SupplierId=item.%Get("supplierId")
            If row.SupplierId="" Set row.SupplierId="(unassigned)"
            Set row.CommittedBucket=item.%Get("committedBucket"), row.RequestedBucket=item.%Get("requestedBucket")
            Set row.CommittedDue=item.%Get("committedDue"), row.CommittedOnTime=item.%Get("committedOnTime")
            Set row.RequestedDue=item.%Get("requestedDue"), row.RequestedOnTime=item.%Get("requestedOnTime")
            If (row.SnapshotDate'=asOf)!(row.CohortStart'=cohortStart)!(row.CommittedOnTime>row.CommittedDue)!(row.RequestedOnTime>row.RequestedDue) {
                Do ..Check($$$ERROR($$$GeneralError,"Supplier delivery fact failed the snapshot or measure contract"))
            }
            Do ..Check(row.%Save())
        }
        TCommit
    } Catch ex {
        If $TLevel TRollback
        Set sc=ex.AsStatus()
    }
    Lock -^HolidayRushSupplierDeliveryStage
    Quit sc
}

ClassMethod ClearStage() [ Private ]
{
    Set statement=##class(%SQL.Statement).%New()
    Do ..Check(statement.%Prepare("DELETE FROM HolidayRush.SupplierDeliveryFact"))
    Set result=statement.%Execute()
    If '$IsObject(result) Do ..Check($$$ERROR($$$GeneralError,"Fact replacement returned no SQL result"))
    Set code=result.%SQLCODE
    If (code'=0)&(code'=100) Do ..Check($$$ERROR($$$GeneralError,"Fact replacement SQLCODE "_code_" "_result.%Message))
}

ClassMethod Check(status As %Status) [ Private ]
{
    If $$$ISERR(status) Throw ##class(%Exception.StatusException).CreateFromStatus(status)
}
}
