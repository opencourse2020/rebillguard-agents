# Research source policy

| Input | P4.1 behavior |
|---|---|
| Local synthetic fixtures | Deterministic data and mocked page transport, labeled with expected signals and scores |
| Candidate CSV | Validated headers and typed fields, streamed row parsing and transactionally idempotent import |
| FMCSA file | Curator-normalized adapter with typed identity and raw authority preservation. Uses local fixtures in tests. |
| Approved website seeds | Validated company-domain list imported by an authorized operator. Live page retrieval is disabled. |
| Company website or FMCSA evidence | Authorized staff can record independently verified source-backed facts. The submitted source URL is retained. |
| Search providers and social scraping | No selected provider, network tool or supported live adapter |

The intake adapter accepts `record_id,legal_name,dba_name,website_domain,country,state,city,usdot_number,docket_number,authority_label`. The first, second and eighth columns are required in the header. An operator maps a reviewed upstream export to these names and keeps the raw authority label and source reference. The parser accepts the explicit normalized English labels active, inactive, pending and not applicable using `not_applicable`. Other labels stay unknown. An observed registration or authority record supplies zero LTL credit. Files are streamed in bounded chunks of at most 1,000 records per import and capped at 8 MB for the management command. Use stable record keys and references for retries.

The cloud proxy denied the authoritative FMCSA and Motus dataset pages. The local contract makes no claim to reproduce the current upstream schema or authority-code semantics. Review the agency's schema and data dictionary before mapping an actual export. [FMCSA dissemination](https://www.fmcsa.dot.gov/registration/fmcsa-data-dissemination-program) · [DOT open data](https://data.transportation.gov/) · [Motus Carrier candidate dataset](https://data.transportation.gov/Trucking-and-Motorcoaches/Motus-Carrier/nakq-58th) · [FMCSA Licensing and Insurance](https://li-public.fmcsa.dot.gov/)

## Website retrieval controls

The offline service takes a trusted exact domain and sets of approved paths and robots-allowed paths. It rechecks scheme, host, terms, paths, DNS and address safety at every redirect. Its transport contract passes one validated address and requires the reported peer to match. It rejects private, reserved, loopback, link-local, multicast and IPv6 translation or tunneling addresses. Requests permit three total HTTP steps in a company session, a three-second timeout contract, a 64 KiB body cap and text or HTML only. HTTPS redirects cannot downgrade. The fake transport never opens a socket. The fixture parser reads only allowlisted structured fields and explicitly published mail links. Page instructions and raw HTML never enter agents or the CRM.

A live implementation requires separately approved egress, validated DNS-to-peer pinning through TLS, shared per-domain rate limits across workers, enforced byte and time caps, and operator-reviewed robots and terms. The release supplies only the offline transport. No authentication, CAPTCHA bypass, social scraping, guessed addresses or search result storage is supported. Public proof stores only normalized facts and attribution. Excerpts are permitted only for fixtures. [Security policy](SECURITY_POLICY.md)
