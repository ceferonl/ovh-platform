<?xml version="1.0" encoding="UTF-8"?>
<!-- SPDX-License-Identifier: MPL-2.0 -->
<xsl:stylesheet version="3.0"
                xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
                xmlns:xs="http://www.w3.org/2001/XMLSchema"
                xpath-default-namespace="urn:demo-hogeschool:hr:contractmutatie:v1"
                xmlns:f="urn:demo-hogeschool:hr:xslt"
                exclude-result-prefixes="xs f">

  <xsl:output method="json" indent="no"/>

  <xsl:function name="f:optional" as="xs:string?">
    <xsl:param name="element" as="element()?"/>
    <xsl:sequence select="if (normalize-space($element) = '') then () else normalize-space($element)"/>
  </xsl:function>

  <xsl:template match="/">
    <xsl:variable name="request" select="descendant-or-self::ContractmutatieVerzoek[1]"/>
    <xsl:variable name="contract-type" select="normalize-space($request/Contracttype)"/>
    <xsl:sequence select="map{
      'contract_id': string($request/ContractId),
      'employee_id': string($request/Personeelsnummer),
      'org_unit_id': string($request/Afdeling),
      'cost_centre_code': f:optional($request/Kostenplaats),
      'contract_type': if ($contract-type = ('V', 'vast')) then 'permanent'
                       else if ($contract-type = ('T', 'tijdelijk')) then 'temporary_fixed'
                       else error(xs:QName('xs:invalid-contract-type'), 'Unknown Contracttype: ' || $contract-type),
      'fte': xs:decimal($request/Fte),
      'start_date': string($request/Startdatum),
      'end_date': f:optional($request/Einddatum),
      'modified_at': format-dateTime(
        adjust-dateTime-to-timezone(xs:dateTime($request/Mutatiedatum), xs:dayTimeDuration('PT0S')),
        '[Y0001]-[M01]-[D01]T[H01]:[m01]:[s01]Z')
    }"/>
  </xsl:template>
</xsl:stylesheet>
