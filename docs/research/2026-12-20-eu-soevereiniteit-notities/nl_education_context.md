# Digital sovereignty in Dutch higher education and the Dutch public sector (state as of December 2026)

Scope note.
These notes cover the Netherlands with EU context where it applies directly.
All dates are explicit.
Primary documents read in full are the OCW Kamerbrief of 2 July 2026, the Herziening rijksbreed cloudbeleid of 3 July 2026 and the DICTU Toetsingsinstrument of January 2026.
Other items come from press and search summaries and are marked as such where the detail could not be checked.

## SURF: what has SURF published or built on digital sovereignty and public values?

### Takeaway
SURF treats sovereignty as an operational programme ("publieke waarden en gedeelde digitale soevereiniteit") built on open-source alternatives (Nextcloud, Mastodon, PeerTube), an AI hub with EduGenAI on its own infrastructure, and the identity layer SURFconext plus eduID.
I found no SURF-owned numerical sovereignty scoring instrument; the closest SURF instrument is the Waardenwijzer (with Kennisnet), a public-values reference, and SURF is a named partner in the OCW exploration of a minimum "soevereiniteitsscore".

### Cited Findings
- SURF offered Nextcloud as an alternative collaboration environment to staff and students in higher education from January 2026, initially for one year, with a minimum of twenty participants per institution and files stored at SURF (Folia, 27 November 2025). [Folia](https://www.folia.nl/actueel/169923/nieuwe-clouddienst-moet-hoger-onderwijs-bevrijden-uit-greep-van-big-tech)
- In that same article, UvA researcher Natali Helberger says "We zijn voor bijna 90 procent afhankelijk van één grote Amerikaanse technologieaanbieder" and notes that users still log in via Microsoft to use the SURF Nextcloud. [Folia](https://www.folia.nl/actueel/169923/nieuwe-clouddienst-moet-hoger-onderwijs-bevrijden-uit-greep-van-big-tech)
- The SURF Nextcloud pilot proved popular enough to be expanded (May 2026). [Resource online / HOP](https://www.resource-online.nl/index.php/2026/05/11/universiteiten-buigen-zich-over-hun-digitale-autonomie/)
- Press reports (not checked against a SURF primary page) say the Nextcloud rollout reached more than 30 institutions in early 2026. [ICT/Magazine](https://www.ictmagazine.nl/blogs/surf-rolt-nextcloud-breed-uit-naar-nederlandse-onderwijsinstellingen/); [anderszo.nl](https://anderszo.nl/surf-toont-de-weg-nextcloud-als-soeverein-alternatief-voor-het-hoger-onderwijs/)
- SURF has a programme manager for "publieke waarden en gedeelde digitale soevereiniteit" (Wladimir Mufty), with pilots for collaboration software, video and AI, and a planned AI hub where open models run on SURF infrastructure. [ICT/Magazine](https://www.ictmagazine.nl/blogs/surf-bouwt-soevereiniteit-stap-voor-stap/)
- The OCW letter of 2 July 2026 names the SURF pilots with Nextcloud, Mastodon and PeerTube as alternatives the ministry will keep stimulating. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- The same letter says institutions in vervolgonderwijs build, with SURF and Npuls, a "veilige, transparante en soevereine infrastructuur" for AI with two parts, the AI-hub and EduGenAI, and institutions added EUR 5 million on top of Npuls funds; the goal is that all vervolgonderwijs institutions can use EduGenAI by end of 2026. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- The letter lists "eigen cloud-oplossingen van bijvoorbeeld SURF" as one route to reduce cloud dependency of education, next to stricter tender requirements for public cloud and, in the longer term, the government-wide sovereign cloud under development. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- SURF and Kennisnet published the Waardenwijzer (2025) as the reference for public values in education; OCW cites it as the basis for the risks of big-tech dependency. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- The SURF Security & Privacy Conference of 25 and 26 June 2026 had sovereignty as a main theme, with a keynote by Bert Hubert. [SURF SEC](https://sec.surf.nl/awareness-en-training/security-privacy-conferentie-2026/)
- SURF publishes a series on its communities site, "8x Digitale Soevereiniteit in het onderwijs en onderzoek", under the Publieke Waarden community. [SURF Communities](https://communities.surf.nl/publieke-waarden/artikel/8x-digitale-soevereiniteit-in-het-onderwijs-en-onderzoek)
- SURFconext applies a minimal disclosure principle, so only strictly necessary personal attributes go to a service. [SURF wiki](https://wiki.surfnet.nl/x/C4_a)

### Inferences
- A data platform demo that authenticates through SURFconext (OIDC) instead of directly against Entra ID aligns with the SURF and OCW direction, because SURFconext and eduID are the sector's own identity layer.
- The Helberger quote shows the weak point of SURF's own sovereign services today: the login still runs via the institution's Microsoft tenant. A demo that shows an identity path independent of Entra (Zitadel federated to SURFconext or eduID) addresses exactly that gap.
- SURF does not appear to offer a ready scoring instrument; teams will be judged against government instruments (DICTU, EU framework) and the UU DAAF.

### Gaps
- I did not find a SURF page that describes a formal SURF vendor sovereignty assessment or cloud risk assessment method with a score. The 2025 Waardenwijzer content itself was not read.
- I did not verify SURF Research Cloud or any SURF Kubernetes or data-platform offering for sovereignty claims.
- I found no 2026 SURF statement that formally positions SURF as a hosting party for institutional data platforms.

## Npuls (and CEDA): sovereignty-related pillars and guidance

### Takeaway
In the OCW letter Npuls is the vehicle for shared digital sector facilities in vervolgonderwijs: eduID (all institutions by 2031), the eduwallet, a shared enrolment facility (usable by all in 2028, used by 85 percent in 2031), the AI hub and EduGenAI, and an afsprakenstelsel with a keurmerk for suppliers.
Npuls also leads the plan for structural governance and funding of digital sector facilities.

### Cited Findings
- Within Npuls, vervolgonderwijs institutions agreed that all institutions use eduID by 2031 at the latest; OCW calls eduID "een belangrijk instrument" for digital autonomy. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- OCW states that identity and access solutions are the first priority for digital autonomy, because they are the gateway to the rest of the ecosystem and are often in the hands of non-European tech providers (per Dialogic research). [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- Npuls works on the eduwallet for value documents and a shared facility for aanmelden, intekenen and inschrijven; the target is availability for all vervolgonderwijs institutions in 2028 and use by 85 percent in 2031. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- Within Edu-V and Npuls, work is ongoing on a joint afsprakenstelsel with a keurmerk for suppliers for uniform and secure data exchange, built on sector architectures (FOSA/MOSA/HOSA) and Edustandaard. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- OCW is involved in an Npuls initiative to make governance and funding of digital sector facilities structural. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- Npuls developed the AI-GO framework for AI literacy. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- OCW names "autonome dataopslag en -uitwisseling van belangrijke onderwijsgegevens" as one of four areas where it wants to work with the sectors on own facilities, next to identity, access to learning materials and responsible AI. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)

### Inferences
- "Autonomous storage and exchange of important education data" is the policy hook for a sovereign institutional data platform; a demo can position itself directly under this OCW and Npuls priority.
- Alignment with HOSA and Edustandaard standards (and later the Npuls keurmerk) is likely to matter as much as hosting location when institutions evaluate data tooling.

### Gaps
- I did not read Npuls's own publications, so its internal pillar names for data and digital autonomy are not confirmed here.
- I found no source that ties CEDA (Centre for Education Data Analytics) to a sovereignty policy or instrument.

## Universities and hogescholen: notable 2025-2026 moves

### Takeaway
In May and June 2026 the universities (UNL) set up the Commissie Digitale Autonomie Universiteiten, chaired by Alexandra van Huffelen, and signed an intentieverklaring with the State; they work on a "digitaal noodpakket" and a baseline of risks.
Hogescholen act mainly through SURF (an "innovatiezone") and make digital autonomy part of their digital strategy, with fewer visible institution-level exit plans than the universities.

### Cited Findings
- UNL created a committee with the government and SURF to map risks and seek short- and long-term solutions; spokesperson Ruben Puylaert said "We moeten eigenlijk een digitaal noodpakket ontwikkelen", with the ICC losing email access under US sanctions as trigger (HOP, 11 May 2026). [Resource online](https://www.resource-online.nl/index.php/2026/05/11/universiteiten-buigen-zich-over-hun-digitale-autonomie/)
- The same article says hogescholen started an "innovatiezone" with SURF some years ago to find alternatives to market parties that do not respect public values, and describes Microsoft use beyond email and office for cloud storage and network security. [Resource online](https://www.resource-online.nl/index.php/2026/05/11/universiteiten-buigen-zich-over-hun-digitale-autonomie/)
- The plan was presented in May 2026 with all 14 universities, the State and SURF; universities intend to negotiate as one block and develop internal alternatives. [IO+](https://ioplus.nl/nl/posts/universiteiten-presenteren-plan-om-zich-los-te-maken-van-big-tech); [NL Times](https://nltimes.nl/2026/05/06/dutch-universities-team-government-reduce-dependence-american-big-tech)
- The Commissie Digitale Autonomie Universiteiten, UNL and the State signed an intentieverklaring to strengthen cooperation on digital autonomy and resilience (June 2026). [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf); [IO+](https://ioplus.nl/nl/posts/universiteiten-en-rijk-bundelen-krachten-voor-digitale-autonomie)
- According to OCW, in hbo "wordt digitale autonomie onderdeel van de digitale strategie", and mbo made digital autonomy a speerpunt in its digitaliseringsroute. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- Utrecht University built the Digital Autonomy Assessment Framework (DAAF), a free self-assessment that scores per application on three levels (external risk, mitigation capacity, importance to core tasks) into an "autonomy score". [UU tools page](https://www.uu.nl/en/organisation/digital-autonomy/tools)
- A CIO Platform article (7 August 2026) reports that DAAF uses 22 indicators over eight dimensions, including contract terms, governance and data accessibility. [CIO Platform](https://www.cio-platform.nl/en/weblog/nieuws-extern-detailpagina/2026/08/07/utrecht-university-uses-a-model-to-assess-and-map-it-sovereignty); the UU page itself only describes three assessment levels, so the two descriptions differ in granularity. [UU tools page](https://www.uu.nl/en/organisation/digital-autonomy/tools)
- OCW explicitly recommends institutions use the UU Digital Autonomy Assessment Framework to decide which applications have the highest urgency. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- UU investigates an own email environment as part of its digital autonomy approach. [UU news](https://www.uu.nl/en/news/utrecht-university-investigates-possibility-of-own-email-environment-in-pursuit-of-greater-digital)
- RUG warns that big-tech vendor lock-in threatens digital autonomy and runs a digital autonomy programme. [AI Wereld](https://aiwereld.nl/nieuws/rijksuniversiteit-groningen-waarschuwt-vendor-lock-in-big-tech-bedreigt-digitale-autonomie); [RUG approach](https://www.rug.nl/about-ug/policy-and-strategy/digital-autonomy/our-approach/?lang=en)
- TU Delft does not categorically exclude international tech companies but demands strict contract terms on data access and storage location (search summary, not checked in full). [ICT/Magazine](https://www.ictmagazine.nl/nieuws/nederlandse-universiteiten-willen-weg-van-big-tech/)
- The UU Institutions for Open Societies Think Paper 7 argues that big-tech dependency conflicts with academic values (academic freedom, data integrity) and public values (privacy, transparency). [IOS Think Paper 7 EN](https://www.uu.nl/sites/default/files/IOS%20Think%20Paper%207%20EN.pdf)

### Inferences
- For a hogeschool the most cited and OCW-endorsed self-assessment is the UU DAAF; a demo that pre-scores its own components with DAAF logic (per application, risk times importance) speaks the language that boards are now being told to use.
- The "noodpakket" framing (continuity when a US service drops out) is a strong argument for a self-hostable data platform with an exit path, because analytics and reporting are among the processes that must survive a tenant lock-out.

### Gaps
- I found no position paper from the Vereniging Hogescholen on digital autonomy, and no De Haagse Hogeschool-specific statement or exit plan.
- The exact title of the UNL plan document and its supplier assessment criteria were not found.

## Dutch government: cloud policy, autonomy strategy, motions, audits, open source, NIS2 and assessment tools

### Takeaway
The Herziening rijksbreed cloudbeleid (3 July 2026) requires a risk analysis, a tested exit plan and notification to CISO Rijk for material cloud use, advises against non-EU-jurisdiction providers for primary processes of essential entities, and references the EU Cloud Sovereignty Framework; it binds the Rijk and ZBOs and is advisory for other public bodies, so it does not formally bind hogescholen.
DICTU published a five-dimension, fifteen-criterion, five-level Toetsingsinstrument Soevereiniteit Clouddiensten (January 2026), and the Cyberbeveiligingswet (NIS2) is in force since 15 August 2026 with higher education designated as "belangrijke entiteit".

### Cited Findings
Rijksbreed cloudbeleid 2026
- The revised policy is dated 3 July 2026, status definitief, and replaces the 2022 policy based on ADR and Algemene Rekenkamer research from 2024 ("Het Rijk in de cloud"), Kamer motions and geopolitics. [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- Scope: binding for all parts of the Rijksoverheid except the Hoge Colleges van Staat and Defensie; ZBOs are "geacht dit beleid te volgen"; other overheidsorganisaties are advised to follow it. Education institutions are not named. [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- Existing cloud use gets a transition period of 4 years, or longer for longer contracts or high cost and risk. [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- A generic "cloud-tenzij" policy is discouraged, and good cloud architecture should decouple application and data from the underlying platform. [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- For material cloud use a documented and self-tested exit plan is mandatory, covering a planned exit and a disruptive interruption (including a backup outside the cloud environment); plans are reviewed yearly; existing use gets 12 months to make one. [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- Footnote 11 states that the EU Cloud Sovereignty Framework gives handles to limit the risk of foreign interference in supplier selection. [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- For vitale aanbieders, Wwke entities and essential entities under the Cyberbeveiligingswet, the policy advises against providers (partly) under non-EU/EEA jurisdiction for their primary process. [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- Email and documents may not be processed in public cloud unless three conditions are met; storage and processing must be within the EEA and Switzerland; for confidential data key management preferably sits with the organisation or a certified third party; special category personal data preferably stays out of public cloud. [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- The policy cites the Kamer wish that by 2029 at least 30 percent of cloud storage and applications bought by the Rijk come from Dutch-European soil (Kamerstukken II 2024/25, 36 574, nr. 5). [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- The policy will be adapted after the expected realisation of a sovereign government cloud suitable for critical digital infrastructure. [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295); press reports say the cabinet wants that cloud at the highest European sovereignty level. [ICT/Magazine](https://www.ictmagazine.nl/blogs/kabinet-kiest-voor-hoogste-soevereiniteitsniveau/)
- The government news release confirms the cloud strategy, exit plan and four-year transition requirements. [Rijksoverheid, 3 July 2026](https://www.rijksoverheid.nl/actueel/nieuws/2026/07/03/strengere-regels-voor-het-gebruik-van-clouddiensten-door-de-rijksoverheid)

DICTU Toetsingsinstrument Soevereiniteit Clouddiensten (January 2026)
- DICTU (Ministry of EZ) built an instrument usable in tender or selection procedures, with objective, transparent and repeatable criteria. [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- Five dimensions with fifteen criteria, each scored on five levels. Juridisch has vestiging, zeggen- en eigenaarschap and toepasselijk recht. Data & AI has data residency, technical access protection (from platform-managed keys up to HYOK plus confidential computing) and legal access protection. Technologie has interoperabiliteit en portabiliteit, open-source, softwaretransparantie and operationele omkeerbaarheid. Operationeel has EU infrastructure and control plane, exclusively European personnel with privileged access, and supply chain resilience. Mens has screening and EU capacity. [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- The Juridisch dimension is a hard precondition, and level 5 for vestiging is "Volledig EU gevestigd en lokaal (NL)". [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- The open-source criterion runs from "Proprietary" (1) to "Volledig opensource" (4) and "Opensource evangelist" (5). [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- The instrument is based on EuroStack and the EC Cloud Sovereignty Framework, replacing EuroStack's "Economisch" dimension with "Mens"; DICTU notes that EuroStack uses a pass-fail on jurisdiction and ownership while the EC framework uses SEAL minimums plus weighted Sovereignty Scores. [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- DICTU notes that the EUCS "High+" level with sovereignty requirements was dropped under pressure from member states and industry, which is why EuroStack and the EC framework became the reference points. [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- The document also cites the government definition of a sovereign cloud as services within a jurisdiction that meet requirements for data localisation and operational autonomy and are protected against direct influence or access by third-country governments. [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- Trade press covered the launch. [Techzine](https://www.techzine.nl/nieuws/infrastructure/576017/dienst-ict-uitvoering-lanceert-toetsingsinstrument-voor-soevereine-cloud/); [BTG](https://btg.org/nieuws/artikel/dictu-introduceert-nieuw-toetsingsinstrument-voor-digitale-soevereiniteit-van-clouddiensten/)

Strategy, motions and political actors
- The DICTU document lists the Nederlandse Digitaliseringsstrategie (2025) with digital sovereignty as one of six priorities, the initiatiefnota "Wolken aan de horizon", the Implementatiekader Risicoafweging Cloudgebruik (2022) and the BIO (2025) as the policy base. [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- The cloud policy refers to a "Visie Digitale Autonomie en Soevereiniteit van de Overheid". [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- The OCW letter says the Staatssecretaris Digitale Economie en Soevereiniteit would send a broader letter on the cabinet's digital autonomy strategy after summer 2026. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- The OCW letter executes the motion Kathmann and Rooderkerk (Kamerstukken II 2025/26, 32 034, nr. 70), which asked to map big-tech vulnerabilities and to work structurally with the education field against big-tech dependency. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- On 1 October 2026 the Rijk, provinces, municipalities and education institutions agreed to use open source more, as reported by the Ministry of EZ; Staatssecretaris Willemijn Aerdts said open source is not automatically the simplest or cheapest option but can contribute to independence. [IO+](https://ioplus.nl/nl/posts/overheid-zet-met-open-source-in-op-onafhankelijkheid). One search summary instead named the State Secretary "Zsolt Aerdts", so the first name should be checked.
- The cabinet says the European open source strategy fits the Dutch "open, tenzij" line for software developed by or for government. [Binnenlands Bestuur](https://www.binnenlandsbestuur.nl/digitaal/nederland-steunt-europese-open-source-first-koers)
- code.overheid.nl, a government platform for sharing open-source code, went live in April 2026. [Dutch IT Channel](https://www.dutchitchannel.nl/news/730694/rijksoverheid-lanceert-eigen-soort-github-code-overheid-nl)
- The Rijksinkoop vision of 16 October 2026 states that procurement contributes to strengthening digital autonomy and security. [Rijksoverheid](https://www.rijksoverheid.nl/actueel/nieuws/2026/10/16/nieuwe-visie-op-rijksinkoop-rijksoverheid-zet-inkoop-in-voor-sterkere-economie-betere-veiligheid-en-meer-efficientie)

Cyberbeveiligingswet (NIS2)
- The Cyberbeveiligingswet and the Wet weerbaarheid kritieke entiteiten entered into force on 15 August 2026 (Stb. 2026, 187 and 189). [Rijksoverheid](https://www.rijksoverheid.nl/actueel/nieuws/2026/08/15/cyberbeveiligingswet-en-wet-weerbaarheid-kritieke-entiteiten-vanaf-vandaag-van-kracht); [NJB](https://www.njb.nl/wetgeving/staatsbladen/cyberbeveiligingswet/)
- The Minister of OCW chose to designate all funded higher-education institutions as "belangrijke entiteit" (not essential) through a Cyberbeveiligingsregeling hoger onderwijs, which was in internet consultation from 12 June 2026; registration and incident notification duties apply from designation, with lighter ex-post supervision. [Eerste Kamer brief 24 June 2026](https://www.eerstekamer.nl/behandeling/20260624/brief_regering_voortgang_aanpak_2/document3/f=/vmys2rjhi3zj.pdf); [Tweede Kamer 2026D32184](https://www.tweedekamer.nl/downloads/document?id=2026D32184)
- UNL and the Vereniging Hogescholen objected that the directive gives no basis for designating higher education, while some researchers argued for "essentiële entiteit". [EUR](https://eur.nl/nieuws/nis2-richtlijn-en-de-nederlandse-cyberbeveiligingswet-onderzoekers-reageren-op-de-omzetting-naar)

### Inferences
- Because hogescholen are "belangrijke entiteit" and not "essentiële entiteit", the cloud policy's advice against non-EU jurisdiction for primary processes does not apply to them directly; the stricter clauses reach them only through OCW's education policy and sector agreements. The policy is still the most concrete government template for exit plans and risk analysis that a hogeschool can copy.
- The DICTU instrument is the most detailed Dutch scoring grid available and is directly usable to score the components of an open-source stack hosted at an EU provider; a self-hosted stack scores high on the technology criteria (open source, transparency, reversibility) and inherits the hosting provider's scores on legal and operational criteria.
- The exit plan requirement (planned exit plus disruptive interruption with an off-cloud backup) maps well onto a demo where the full stack is redeployable by one command and data sits in open formats (Parquet via DuckLake, PostgreSQL).

### Gaps
- I did not confirm whether the Cyberbeveiligingsregeling hoger onderwijs is formally in force as of December 2026.
- I did not find the full text of the 2025 "Strategie Digitale Autonomie" or the post-summer 2026 letter of the Staatssecretaris, so its content is not covered.
- I did not read the Algemene Rekenkamer report "Het Rijk in de cloud" (2024) directly; it is known here only as a basis cited by the cloud policy.
- I did not check BIO2 publication status separately; DICTU only references "BIO, 2025".

## Procurement: weighing sovereignty in Dutch and EU public procurement

### Takeaway
The instruments being referenced are the EC Cloud Sovereignty Framework (SEAL levels plus a weighted sovereignty score), DICTU's instrument for Dutch government tenders, and, for education specifically, an OCW exploration of procurement conditions and a minimum "soevereiniteitsscore" for essential education processes.
I found no PIANOo guidance or published EMVI weightings for sovereignty.

### Cited Findings
- OCW wants to explore with SURF, SIVON, Kennisnet and institutions which elements in procurement conditions strengthen digital autonomy, such as interchangeability with other providers, requirements on the level of sovereignty "zoals met een soevereiniteitsscore", a preference for open source, an exit strategy and the choice for European solutions; digital autonomy is not yet a standard part of institutions' procurement conditions. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- OCW and EZK explore, with SURF, SIVON and the sector associations, whether a minimum "soevereiniteitscore" for suppliers of essential education processes is feasible, in line with the proposed EU Cloud and AI Development Act (CADA). [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- Institutions spend 5 to 8 percent of their budget on digital facilities each year, giving the sector collective purchasing power. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- The EU Tech Sovereignty package of 3 June 2026 included CADA and an Open-Source Strategy. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- The Netherlands will take a leading role in a European Digital Infrastructure Consortium (EDIC) on digital autonomy in education. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- The EC Cloud Sovereignty Framework produces a SEAL level (thresholds; SEAL-0 is no sovereignty, SEAL-1 jurisdictional only, up to SEAL-4 full sovereignty) and a separate sovereignty score over eight objectives; the Commission used it in an EUR 180 million sovereign cloud award to four providers in April 2026 and encourages all organisations to use it. [EC explainer, 1 June 2026](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_nl); [EC framework document](https://commission.europa.eu/document/download/2ad80a48-166f-4c77-a513-80c53ca2a128_en)
- The Dutch cloud policy explicitly points to the EU Cloud Sovereignty Framework for supplier selection. [Herziening rijksbreed cloudbeleid 2026](https://www.tweedekamer.nl/downloads/document?id=2026D35295)
- DICTU positions its criteria as deployable in tender and selection procedures. [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- The Rijk handreiking "Publieke waarden en rechten bij aanbesteden van ICT" (2022) derives values such as continuity, vendor independence and market competition from the "Open, tenzij" letter and describes scenarios from a simple open-source licence requirement upward. [Rijksoverheid handreiking 2022](https://rijksoverheid.nl/binaries/rijksoverheid/documenten/rapporten/2022/05/18/publieke-waarden-en-rechten-bij-aanbesteden-van-ict---handreiking-aanbesteden-van-open-source-software-ii/publieke-waarden-en-rechten-bij-aanbesteden-van-ict.pdf)
- Government answers of April 2026 state that ARBIT terms contain conditions supporting digital autonomy and sovereignty. [Rijksoverheid, 24 April 2026](https://www.rijksoverheid.nl/documenten/2026/04/24/antwoordenkamervragenoverdeaanbestedingenvandecategoriesoftware)

### Inferences
- A hogeschool tender in 2027 will likely combine DICTU-style or EC-framework scoring with a minimum level and EMVI weighting on open source and exit; presenting the demo's components with a SEAL-style self-assessment and DICTU criteria anticipates that.
- For an open-source stack the procurement question shifts from the software licence to the hosting and support provider; OVHcloud would be scored on the legal and operational dimensions (EU HQ, ownership, control plane, EU personnel), which is where the EC framework and DICTU criteria bite.

### Gaps
- No PIANOo page or EMVI weighting example for sovereignty was found.
- The EC framework's 48 criteria and the minimum SEAL used in the EUR 180 million award were not read in detail.
- I did not verify whether OVHcloud was among the four providers in the EC award.

## How does Microsoft Entra ID usage interact with sovereignty goals?

### Takeaway
Identity is OCW's stated first priority for digital autonomy, because identity solutions are the gateway to the ecosystem and are often non-European; the sector answer is SURFconext plus eduID (all vervolgonderwijs institutions by 2031).
Entra ID keeps most EU customer data inside Microsoft's EU Data Boundary but has documented partial transfers, and as a US-owned service it remains within reach of US jurisdiction; in practice even SURF's sovereign Nextcloud still depends on a Microsoft login at institutions.

### Cited Findings
- OCW: the first priority for digital autonomy lies with identity and access solutions, which Dialogic found are often in the hands of non-European tech providers. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- SURFconext gives students and staff one login to all digital facilities, and eduID gives a learner an institution-independent identity "voor, tijdens én na de studie"; all vervolgonderwijs institutions agreed within Npuls to use eduID by 2031. [Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)
- Microsoft documents Entra SSO integration with SURFconext, so institutions commonly use Entra as the upstream IdP behind SURFconext. [Microsoft Learn](https://learn.microsoft.com/entra/identity/saas-apps/surfconext-tutorial)
- Entra ID stores and processes most customer data within the EU Data Boundary for EU/EFTA customers, with documented temporary and ongoing partial transfers outside it. [Microsoft Learn, Entra data storage EU](https://learn.microsoft.com/lt-lt/entra/fundamentals/data-storage-eu); [Microsoft Learn, EUDB temporary partial transfers](https://learn.microsoft.com/nl-nl/privacy/eudb/eu-data-boundary-temporary-partial-transfers)
- DICTU states that under the US CLOUD Act jurisdiction follows the parent company and not the data location, and that encryption only protects if the organisation itself holds the keys. [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- DICTU calls Microsoft's role in US sanctions against the ICC chief prosecutor a serious wake-up call that made hypothetical risks tangible. [DICTU Toetsingsinstrument v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)
- Users of SURF's Nextcloud still log in via Microsoft at the UvA, so the service is not yet independent of Microsoft. [Folia](https://www.folia.nl/actueel/169923/nieuwe-clouddienst-moet-hoger-onderwijs-bevrijden-uit-greep-van-big-tech)
- A 2023 SURF presentation reported many discussions with Microsoft about eduID access to Microsoft 365 apps and "no green light yet". [SURF at REFEDS 47](https://wiki.geant.org/download/attachments/633275535/20231011-SURFTIatREFEDS47.pdf?api=v2)

### Inferences
- A data platform that federates Zitadel to SURFconext keeps working when the Entra tenant behind SURFconext is unavailable only if eduID or a local fallback is also accepted; configuring eduID as a second upstream IdP is the cleanest "noodpakket" story.
- Using Entra directly as the OIDC issuer for the platform would score low on DICTU's legal and operational criteria for the identity component and would contradict the OCW priority, even if all data stays on EU infrastructure.
- Because hogescholen will keep Entra for staff for years, the defensible position is to make Entra one replaceable upstream behind a self-hosted broker (Zitadel), with authorisation and roles held in the platform.

### Gaps
- I found no SURF or OCW document that analyses Entra ID's CLOUD Act exposure specifically for education.
- I did not verify whether eduID access to Microsoft 365 changed after 2023.
- I found no hogeschool-specific plan to replace Entra ID.
