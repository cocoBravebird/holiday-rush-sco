Class HolidayRush.SupplierDeliveryCube Extends %DeepSee.CubeDefinition
{
XData Cube [ XMLNamespace = "http://www.intersystems.com/deepsee" ]
{
<cube xmlns="http://www.intersystems.com/deepsee" name="HolidayRushSupplierDelivery" displayName="Holiday Rush Supplier Delivery" sourceClass="HolidayRush.SupplierDeliveryFact">
  <dimension name="Supplier">
    <hierarchy name="H1">
      <level name="SupplierId" sourceProperty="SupplierId"/>
    </hierarchy>
  </dimension>
  <measure name="CommittedDue" sourceProperty="CommittedDue" aggregate="SUM"/>
  <measure name="CommittedOnTime" sourceProperty="CommittedOnTime" aggregate="SUM"/>
  <measure name="RequestedDue" sourceProperty="RequestedDue" aggregate="SUM"/>
  <measure name="RequestedOnTime" sourceProperty="RequestedOnTime" aggregate="SUM"/>
  <calculatedMember name="CommittedOnTimePct" dimension="MEASURES" valueExpression="(100.0 * [Measures].[CommittedOnTime]) / [Measures].[CommittedDue]" formatString="0.00"/>
  <calculatedMember name="RequestedOnTimePct" dimension="MEASURES" valueExpression="(100.0 * [Measures].[RequestedOnTime]) / [Measures].[RequestedDue]" formatString="0.00"/>
</cube>
}
}
