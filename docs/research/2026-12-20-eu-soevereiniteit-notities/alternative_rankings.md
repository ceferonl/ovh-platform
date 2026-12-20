# Alternatives to eusovereigntyscore.eu for rating digital sovereignty

Research date is 20 December 2026.
Each item carries its own date.
Citations follow each finding in brackets.

## Which alternatives exist, and what does each one measure?

### Takeaway

The serious, authoritative instruments are criteria frameworks for cloud services and providers.
These are the EC Cloud Sovereignty Framework (Oct 2025), BSI C3A (Apr 2026), the Dutch DICTU Toetsingsinstrument (Jan 2026), SecNumCloud and Gaia-X labels.
The per-product scoring sites (sovereigntyindex.eu, eusovereigntyscore.eu, european-alternatives.eu) are private initiatives with low formal authority.
No official EU or Dutch instrument scores individual self-hosted open-source components.

### Cited Findings

#### European Commission Cloud Sovereignty Framework (CSF), EU level

- The Commission presented the framework in October 2025. It sets criteria, assurance levels (SEAL) and a scoring method for strategic, legal, operational and technological sovereignty of cloud services. [Commission explainer, 1 June 2026](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en)
- The framework gives two complementary scores. The first is SEAL thresholds, where SEAL-2 means data sovereignty, SEAL-3 technological autonomy and SEAL-4 full sovereignty. The second is an overall sovereignty score on 48 criteria in eight categories. [Commission explainer, 1 June 2026](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en)
- The eight categories are strategic, legal and jurisdictional, data and AI, operational, supply chain, technological, security and compliance, and environmental sustainability. [Commission explainer, 1 June 2026](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en)
- The EuroStack blog describes the same framework as eight Sovereignty Objectives (SOV-1 to SOV-8) and a five-tier SEAL scale from SEAL-0 (no sovereignty) to SEAL-4. It cites more than 100 individual criteria, which conflicts with the Commission's figure of 48. [EuroStack, "Measuring European Cloud Sovereignty", April 2026](https://eurostack.eu/?p=9980); contradicted on the count by [Commission explainer](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en)
- The Commission used the framework in a tender under the Cloud III Dynamic Purchasing System and awarded a EUR 180 million contract to four providers in April 2026. It encourages public and private organisations to use the framework. [Commission explainer, 1 June 2026](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en)
- Dries Buytaert states that the framework weights Technology Sovereignty (SOV-6) at 15% of the composite score. Open licensing is one of four factors inside SOV-6, so open source counts for little. He proposes more weight for open licensing, a split between permissive and copyleft licences, and a check on copyright concentration and relicensing risk. [dri.es, 10 February 2026](https://dri.es/the-software-sovereignty-scale)
- SUSE launched a commercial "Cloud Sovereignty Framework Self Assessment" tool based on the CSF in January 2026. It is a vendor tool, so it is not independent. [Dutch IT Channel, 29 January 2026](https://www.dutchitchannel.nl/news/723634/suse-helpt-organisaties-digitale-strategie-af-te-stemmen-op-europese-richtlijnen)

#### EUCS (ENISA cloud certification scheme), EU level

- The EUCS was on hold in February 2026 because of disagreement about sovereignty provisions. [Clifford Chance briefing, February 2026](https://www.cliffordchance.com/content/dam/cliffordchance/briefings/2026/02/eu-cyber-reforms-proposed-including-overhauled-cybersecurity-act.pdf)
- The Commission says work on EUCS is expected to resume. The revised Cybersecurity Act plus the upcoming Cloud and AI Development Act (CADA) would cover sovereignty and non-technical risks. [Commission cybersecurity package FAQ](https://digital-strategy.ec.europa.eu/en/faqs/cybersecurity-package-questions-answers)
- Earlier EUCS drafts had a fourth level "High+" with strict sovereignty criteria (European ownership, control and legal protection). Pressure from some member states and industry removed it. [DICTU Toetsingsinstrument, January 2026, section 4.1.3](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- I found no source that shows an adopted EUCS with sovereignty requirements as of December 2026. The certification levels that DICTU lists are Basic, Substantial and High. [DICTU, section 4.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)

#### EU Open Source Strategy (June 2026)

- The Commission adopted a new Open Source Strategy on 3 June 2026 as part of the European Technological Sovereignty Package. It promotes European open alternatives to non-EU proprietary solutions in critical domains. [Commission news, 3 June 2026](https://commission.europa.eu/news-and-media/news/commission-boosts-open-and-interoperable-digital-ecosystems-public-administrations-2026-06-03_en); [Open source strategy page](https://digital-strategy.ec.europa.eu/en/policies/open-source-strategy)
- The strategy announces an EU assessment framework for open source, dependency analysis, critical dependency mapping, mirroring and an Open Source Maintenance Instrument. [Commission news, 3 June 2026](https://commission.europa.eu/news-and-media/news/commission-boosts-open-and-interoperable-digital-ecosystems-public-administrations-2026-06-03_en)

#### BSI C3A and C5 (Germany)

- The BSI published "Criteria Enabling Cloud Computing Autonomy" (C3A) on 27 April 2026, together with C5:2026. C3A builds on six of the eight CSF objectives. [heise, April 2026](https://heise.de/-11272828); [Digital Policy Alert](https://digitalpolicyalert.org/change/19202-criteria-enabling-cloud-computing-autonomy)
- The C3A criteria have IDs such as SOV-4-01-C1 (staff with access need EU citizenship and residence) and SOV-4-01-C2 (German residence). They cover decoupling from a non-European operator, jurisdiction, staff and a "defence case" handover to federal authorities. [heise, April 2026](https://heise.de/-11272828)
- C3A is not binding in itself. It can become a minimum requirement through law or tenders. [heise, April 2026](https://heise.de/-11272828); [SAP interview with BSI vice president Caspers, April 2026](https://news.sap.com/2026/04/bsi-vp-thomas-caspers-c3a-cloud-sovereignty-sap/)
- CISPE criticises C3A and says it cements dependence on the large US providers. [heise](https://heise.de/-11312438)
- ANSSI and BSI published a joint statement on cloud sovereignty criteria on 17 November 2025. [ANSSI](https://cyber.gouv.fr/en/publications/joint-statement-anssi-and-bsi-cloud-sovereignty-criteria). One aggregator dates it to March 2026, which conflicts with the ANSSI page. [donneespersonnelles.fr](https://www.donneespersonnelles.fr/secnumcloud-certification)
- Bitkom published a position paper on cloud sovereignty criteria in Europe in May 2026. I did not read its content. [Bitkom PDF](https://www.bitkom.org/sites/main/files/2026-05/bitkom-position-paper-cloud-sovereignty-criteria-in-europe.pdf)

#### ZenDiS, openDesk and openCode (Germany)

- ZenDiS opened a consultation on a criteria catalogue for digital sovereignty at souveränitätscheck.de. The consultation ran until 15 May 2026. The catalogue is meant to guide the selection of software and digital infrastructure by government. [heise, 2 April 2026](https://heise.de/-11244529)
- I found no published final version of the ZenDiS catalogue, and no source says that it scores individual products.
- ZenDiS admitted STACKIT as the first "Approved Sovereign Service Provider" for openDesk. A BSI C5 attestation is one requirement. The programme started in September 2026. [Borncity](https://borncity.com/news/stackit-bei-zendis-erster-souveraener-cloud-anbieter-fuer-opendesk/)
- openCode.de has more than 13,000 users and 5,700 projects. It is a platform where German authorities develop and share open source. [Borncity](https://borncity.com/news/stackit-bei-zendis-erster-souveraener-cloud-anbieter-fuer-opendesk/)

#### SecNumCloud (France, ANSSI)

- SecNumCloud is a qualification by ANSSI. Qualified services appear in the ANSSI catalogue, which ANSSI updates at least monthly. [ANSSI catalogue PDF](https://cyber.gouv.fr/sites/default/files/document/catalogue-produits-services-qualifies-agrees-certifies-anssi.pdf)
- About nine or ten providers held a qualification in 2026. Sources differ on the exact count. [donneespersonnelles.fr](https://www.donneespersonnelles.fr/secnumcloud-certification)
- A vendor blog lists 3DS Outscale, OVHcloud, Cloud Temple, Worldline and Cegedim with IaaS qualifications. It also says AWS European Sovereign Cloud is not qualified. [Qovery, October 2026](https://www.qovery.com/blog/sovereign-cloud-options-french-public-sector-secnumcloud-vs-aws-europe)
- OVHcloud reports a third qualification for its SNC Cloud Platform. [OVHcloud press release](https://corporate.ovhcloud.com/en/newsroom/news/ovhcloud-obtains-secnumcloud-qualification-snc-cloud-platform/)

#### Gaia-X labels

- The Gaia-X Compliance Document replaces the older Trust Framework and Labelling documents. The latest versions I found are 25.10 and the 25.11 architecture document. [Gaia-X Compliance Document 25.10](https://docs.gaia-x.eu/policy-rules-committee/compliance-document/25.10/Introduction_and_scope/); [Gaia-X label levels glossary 25.11](https://docs.gaia-x.eu/glossary/25.11/label_levels)
- Gaia-X has a baseline "Standard Compliance" and three Label Levels. Level 2 and Level 3 need attestations from third parties. Attestations are valid at the time of assessment. [Gaia-X glossary](https://docs.gaia-x.eu/glossary/25.11/label_levels); [Labels Document 2024](https://gaia-x.eu/wp-content/uploads/2024/03/Labels-Document_2024_FINAL-V2.pdf)
- I found no 2026 source on Gaia-X label uptake.

#### EuroStack

- EuroStack published a "Buy European" procurement framework in September 2025. It defines a sovereign provider on five dimensions, and jurisdiction and governance is a mandatory pass/fail prerequisite. [EuroStack, 29 September 2025](https://eurostack.eu/wp-content/uploads/2025/09/buy-european-a-framework-for-strategic-procurement-29-september-25.pdf)
- DICTU summarises the difference. EuroStack uses strict pass/fail on jurisdiction and ownership, so non-European providers cannot reach the top level. The CSF uses SEALs as a minimum entry requirement plus weighted scores. [DICTU, section 4.3](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- A comparison of the CSF with the EuroStack proposal is available. [euro-stack.com, October 2025](https://euro-stack.com/blog/2025/10/cloud-sovereignty-framework-comparison)

#### Netherlands

- DICTU (the ICT service of the ministries LNV, EZ and KGG) published "Soevereiniteit clouddiensten: Toetsingsinstrument" v1.0.1 in January 2026. It has five dimensions: Juridisch, Data & AI, Technologie, Operationeel and Mens. Each criterion has a 1 to 5 sovereignty level. [DICTU PDF](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf); [Binnenlands Bestuur](https://www.binnenlandsbestuur.nl/digitaal/nieuw-instrument-om-clouddiensten-te-toetsen)
- The DICTU criteria are vestiging, zeggenschap en eigenaarschap, toepasselijk recht, data residency, technische toegangsbeveiliging, interoperabiliteit en portabiliteit, open source, software transparantie, operationele omkeerbaarheid, EU-infrastructuur en control plane, exclusief Europees personeel, supply chain resilience, training en screening, and capaciteit en vaardigheden. [DICTU PDF, chapter 5](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- The DICTU open-source criterion runs from level 1 "Proprietary" to level 5 "Opensource evangelist". Level 4 means fully open source with large active communities. Level 5 adds that the provider contributes to the open-source software it uses. [DICTU PDF, section 5.3.2](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- DICTU based the five dimensions mostly on EuroStack and replaced "Economisch" with "Mens". It says the CSF SEALs appeared after DICTU had made its levels. DICTU used the instrument to assess some hyperscalers, but the public PDF does not show those scores. [DICTU PDF, sections 1.1 and 4.3](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- The cabinet published a vision on digital autonomy and sovereignty on 12 December 2025. [Rijksoverheid, 12 December 2025](https://www.rijksoverheid.nl/actueel/nieuws/2025/12/12/nieuwe-visie-legt-fundament-voor-een-autonome-en-soevereine-digitale-overheid)
- The revised Rijkscloudbeleid of 3 July 2026 requires a cloud strategy before use of public cloud, with risks such as single-vendor dependence and non-EU/EEA law. It requires an exit plan for important services. It advises critical organisations against providers under non-EU/EEA law for core tasks. It advises against public cloud for e-mail and document management. Existing services have four years to comply. [Rijksoverheid, 3 July 2026](https://www.rijksoverheid.nl/actueel/nieuws/2026/07/03/strengere-regels-voor-het-gebruik-van-clouddiensten-door-de-rijksoverheid)
- The Rijkscloudbeleid applies to Rijksoverheid organisations. The news item does not mention education institutions, and it does not prescribe a scoring instrument. [Rijksoverheid, 3 July 2026](https://www.rijksoverheid.nl/actueel/nieuws/2026/07/03/strengere-regels-voor-het-gebruik-van-clouddiensten-door-de-rijksoverheid)
- A parliamentary document warns that suppliers attach the "soeverein" sticker without clear criteria. [Tweede Kamer, 2026D34381](https://www.tweedekamer.nl/downloads/document?id=2026D34381)
- The OCW ministers sent a letter on 2 July 2026 about the dependence of education on non-European technology providers. It mentions collective control of essential services and a stepwise approach. [Tweede Kamer, 2026D35088](https://www.tweedekamer.nl/downloads/document?id=2026D35088)
- Universities, the State and SURF signed a declaration of intent in May 2026 to work together on digital autonomy in higher education and research. [Dutch IT Channel, 6 May 2026](https://www.dutchitchannel.nl/news/731223/universiteiten-rijk-en-surf-bundelen-krachten-voor-eigen-it-koers)
- SURF runs a Nextcloud pilot as an alternative to Microsoft 365. Radboud University takes part from April to December 2026. [Radboud University](https://www.ru.nl/medewerkers/actuele-themas/digitale-soevereiniteit-nextcloud-pilot)
- VNG published a cloud guide for municipalities in July 2026. I did not read its content. [VNG PDF](https://vng.nl/sites/default/files/2026-07/handreiking-cloud-voor-gemeenten.pdf)

#### Per-product scoring sites and indexes

- sovereigntyindex.eu grades 226 services on eight dimensions grouped as Governance (Ownership, Law, Data), Control (Operation, Suppliers, Technology) and Resilience (Security, Environment). Each dimension gets a letter A to E and the total is 0 to 100. The site says it is inspired by the EC CSF and uses public evidence. It rebuilt its scoring on 17 November 2026, so older scores are not comparable. The home page does not name the operator. [sovereigntyindex.eu](https://sovereigntyindex.eu/)
- sovereigntyindex.eu covers end-user categories such as office suites, e-mail, messaging, browsers and operating systems. Examples are LibreOffice (78) and Debian (64). [sovereigntyindex.eu](https://sovereigntyindex.eu/)
- european-alternatives.eu is a catalogue of European alternatives for cloud and SaaS products. It gives an "EU hosted" label and a green-energy marker. It does not give numeric scores. [european-alternatives.eu](https://european-alternatives.eu/); [About page](https://european-alternatives.eu/about)
- The EU Vetted directory lists hosting region, ownership, CLOUD Act exposure and DPA details per tool. I did not verify it directly. [Search summary listing European directories](https://cybernews.com/tech/european-purpose-alternatives/)
- Nextcloud published a Digital Sovereignty Index in 2025 that ranks countries on about 50 open-source apps. Finland led with 64.5. It ranks countries and not products. [Linuxiac](https://linuxiac.com/finland-tops-nextcloud-first-digital-sovereignty-index/)
- The Software Sovereignty Scale by Dries Buytaert (10 February 2026) grades software A to E. A is copyleft without relicensing risk, B is copyleft with relicensing risk, C is permissive open source, D is European proprietary and E is foreign proprietary. It is a personal proposal without an official status. [dri.es](https://dri.es/the-software-sovereignty-scale)
- The Linux Foundation "State of Open Source in Europe 2026" is a survey. 94% of respondents call digital sovereignty important. It does not score software. [DEV Community summary](https://dev.to/echakiri/the-2026-state-of-open-source-in-europe-report-puts-sovereignty-in-numbers-eom)

#### Open-source health scores

- OpenSSF Scorecard scores open-source repositories from 0 to 10 on 18 automated security checks. It measures security practice and does not measure jurisdiction or ownership. [OpenSSF Scorecard on GitHub](https://github.com/ossf/scorecard); [CISA](https://cisa.gov/resources-tools/services/openssf-scorecard)
- A DB Systel CTO argued that Scorecard and CHAOSS miss important factors for project assessment. CHAOSS defines metrics without weights. DB Systel uses its own "Open Source Red Flag Checker" as an addition. [LWN](https://lwn.net/SubscriberLink/1013614/b3743b7875dc41ae/)

### Inferences

- For a Dutch public organisation the DICTU instrument is the closest ready-to-use Dutch criteria set, because it comes from a Rijk ICT provider and uses Dutch law.
- C3A and the CSF are the reference frameworks that other national tools now copy. A team that maps its assessment to CSF objectives can later align with C3A, DICTU and procurement criteria.
- sovereigntyindex.eu and eusovereigntyscore.eu are useful as quick signals. Their unknown or private operators and recent methodology changes make them weak evidence for formal decisions.

### Gaps

- I could not read the full CSF PDF, so the exact SEAL-0 and SEAL-1 definitions and the SOV weights come from secondary sources.
- The final ZenDiS criteria catalogue was not found.
- I did not check Sovereign Cloud Stack (SCS), Deutsche Verwaltungscloud, OSOR, OpenForum Europe, the Sovereign Tech Agency criteria, Forum Standaardisatie, NORA, Logius, Clingendael or TNO, because of the tool-call budget.
- I found no SURF or Npuls sovereignty assessment of cloud vendors or software in 2026 sources.
- I did not check Gartner, IDC, Forrester or Capgemini sovereign cloud evaluations.
- The eusovereigntyscore.eu About page returned HTTP 403, so its methodology is not verified here.

## Which produce per-product scores and which give only criteria?

### Takeaway

Only private sites give public per-product scores.
Official instruments give criteria and levels, and a qualification list (SecNumCloud) or attestation (Gaia-X labels) for cloud services only.

### Cited Findings

- Per-product scores come from sovereigntyindex.eu, which scores 226 services from A to E and 0 to 100. [sovereigntyindex.eu](https://sovereigntyindex.eu/)
- Per-product scores also come from eusovereigntyscore.eu. A search snippet says it scores open source that the customer runs itself higher on key custody, and lists many Apache projects at 71. I could not open the page to confirm this. [eusovereigntyscore.eu country list](https://eusovereigntyscore.eu/en/countries/us)
- A per-service pass/fail list comes from SecNumCloud through the ANSSI catalogue. [ANSSI catalogue](https://cyber.gouv.fr/sites/default/files/document/catalogue-produits-services-qualifies-agrees-certifies-anssi.pdf)
- Per-service attestation comes from Gaia-X Label Levels 1 to 3. [Gaia-X glossary](https://docs.gaia-x.eu/glossary/25.11/label_levels)
- Criteria and levels without public scores come from the CSF, C3A, DICTU, EuroStack and the ZenDiS consultation. [Commission explainer](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en); [heise on C3A](https://heise.de/-11272828); [DICTU PDF](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf); [heise on ZenDiS](https://heise.de/-11244529)
- The CSF did produce scores inside the Commission tender, but the Commission did not publish per-provider scores on the explainer page. [Commission explainer](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en)
- OpenSSF Scorecard produces per-repository scores for security practice only. [OpenSSF Scorecard](https://github.com/ossf/scorecard)

### Inferences

- A team that needs a score for its own stack must apply a framework itself. No authority publishes ready scores for a self-built stack.

### Gaps

- I do not know if DICTU will publish its hyperscaler assessments.

## Which cover self-hosted open-source software such as Dagster, DuckDB, PostgreSQL, Kubernetes, Zitadel and Traefik?

### Takeaway

None of the official frameworks rate self-hosted open-source components directly.
They rate the cloud service or provider that runs them.
Open source is one criterion inside the technology dimension.

### Cited Findings

- sovereigntyindex.eu does not list PostgreSQL, Kubernetes, DuckDB, Dagster, Traefik or Zitadel. Its search returns "No service matches this search" for them. It does list Nextcloud, ownCloud, Mattermost and Debian. [sovereigntyindex.eu](https://sovereigntyindex.eu/)
- The DICTU instrument assesses cloud services and their suppliers. Open source is one of its fourteen criteria (section 5.3.2). [DICTU PDF](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- In the CSF, open licensing is one of four factors in SOV-6, which has a 15% weight. [dri.es](https://dri.es/the-software-sovereignty-scale)
- The Software Sovereignty Scale rates software by licence and copyright control, so it applies to self-hosted components. [dri.es](https://dri.es/the-software-sovereignty-scale)
- OpenSSF Scorecard runs on any public repository, so it applies to the GitHub repositories of these projects. It measures security practice only. [OpenSSF Scorecard](https://github.com/ossf/scorecard)
- The EU Open Source Strategy announces an EU assessment framework and dependency mapping for critical open source. Details were not public in the sources I found. [Commission news, 3 June 2026](https://commission.europa.eu/news-and-media/news/commission-boosts-open-and-interoperable-digital-ecosystems-public-administrations-2026-06-03_en)

### Inferences

- For a self-hosted stack the sovereignty question splits in two. The hosting layer (data centre, Kubernetes provider, object storage) fits the CSF, C3A and DICTU. Each component fits a licence and governance check (Buytaert scale, foundation or single vendor, CLA, relicensing history) plus Scorecard for security.
- Several SRDP components carry relicensing risk under the Buytaert logic because one company holds the copyright. Examples are Dagster (Dagster Labs), Traefik (Traefik Labs) and Zitadel (Zitadel AG, Swiss). PostgreSQL and Kubernetes (CNCF) have neutral governance. This inference is mine and was not checked against a source in this research.

### Gaps

- I found no index that rates the governance and jurisdiction of these specific open-source projects.

## Which dimensions recur across frameworks?

### Takeaway

Jurisdiction and ownership, data location and access, operational control, technology openness (open source, open standards, portability), supply chain and exit/reversibility recur in every framework.
Staff and security appear in most frameworks, and environment appears in the CSF and sovereigntyindex.eu.

### Cited Findings

- CSF categories: strategic, legal and jurisdictional, data and AI, operational, supply chain, technological, security and compliance, environmental sustainability. [Commission explainer](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en)
- DICTU dimensions: Juridisch, Data & AI, Technologie, Operationeel, Mens. [DICTU PDF](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- DICTU states that EuroStack and the CSF share the dimensions legal, technical, operational, data and economic. They identify the same risks of non-European jurisdiction, technological lock-in and limited operational control. [DICTU PDF, section 4.3](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- sovereigntyindex.eu dimensions: Ownership, Law, Data, Operation, Suppliers, Technology, Security, Environment. [sovereigntyindex.eu](https://sovereigntyindex.eu/)
- C3A uses six of the eight CSF objectives and adds staff and "defence case" criteria. [heise](https://heise.de/-11272828)
- DICTU explains that the CLOUD Act makes jurisdiction follow the parent company, not the data location. Encryption helps only when the organisation holds the keys. [DICTU PDF, section 4.1.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- The Rijkscloudbeleid adds a mandatory exit plan and a cloud strategy that names vendor dependence. [Rijksoverheid, 3 July 2026](https://www.rijksoverheid.nl/actueel/nieuws/2026/07/03/strengere-regels-voor-het-gebruik-van-clouddiensten-door-de-rijksoverheid)
- Buytaert adds licence type and copyright concentration, which the cloud frameworks underweight. [dri.es](https://dri.es/the-software-sovereignty-scale)

### Inferences

- A combined checklist for SRDP can use these dimensions: jurisdiction and ownership, data location and key custody, operational control and staff, supply chain, technology openness (licence, governance, standards), portability and exit, security, environment.

### Gaps

- I did not get the exact SOV weights from the CSF primary document.

## Which are most authoritative for Dutch public and education organisations?

### Takeaway

The EC Cloud Sovereignty Framework and the Dutch Rijk instruments (Rijkscloudbeleid of July 2026 and the DICTU Toetsingsinstrument) carry the most weight.
BSI C3A is the most detailed national criteria set.
No sector framework from SURF, Npuls or OCW was found for education.

### Cited Findings

- The Commission recommends the CSF to public and private organisations and used it in its own procurement. [Commission explainer](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en)
- A Dutch non-paper to the Commission in April 2026 refers to the CSF. [Search summary of Tweede Kamer documents](https://www.tweedekamer.nl/downloads/document?id=2026D34382)
- DICTU says its instrument can be used in tender and selection procedures. [DICTU PDF, section 1.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- The Rijkscloudbeleid binds Rijksoverheid organisations. The State Secretary will consult with other government layers on a government-wide policy. [Rijksoverheid, 3 July 2026](https://www.rijksoverheid.nl/actueel/nieuws/2026/07/03/strengere-regels-voor-het-gebruik-van-clouddiensten-door-de-rijksoverheid)
- The OCW letter of 2 July 2026 and the May 2026 declaration of intent with SURF show that a sector approach for education is in preparation. [Tweede Kamer, 2026D35088](https://www.tweedekamer.nl/downloads/document?id=2026D35088); [Dutch IT Channel, 6 May 2026](https://www.dutchitchannel.nl/news/731223/universiteiten-rijk-en-surf-bundelen-krachten-voor-eigen-it-koers)

### Inferences

- A hogeschool is not bound by the Rijkscloudbeleid. Its requirements (cloud strategy, exit plan, avoid non-EU law for core tasks) are still the likely benchmark that SURF and OCW will follow.
- For a defensible assessment of SRDP, the team can use DICTU or CSF dimensions for the hosting layer. It can add a licence and governance check per component, and it can use OpenSSF Scorecard for security. Private score sites are a secondary source.

### Gaps

- I found no SURF or Npuls instrument, and I did not check the parliamentary motions on US cloud dependency.
- I did not check whether Forum Standaardisatie or NORA have published sovereignty criteria.
