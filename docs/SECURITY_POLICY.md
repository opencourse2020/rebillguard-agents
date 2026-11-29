# P1 security policy

The only accepted startup combination is fake provider, dry-run mode and disabled external actions. The policy function denies every proposal. The project has no email, HTTP research, model API, customer, production shell or payment adapter. The worker, Redis and database share an internal Compose network. Only the web service joins the port-publishing network.

Use disposable development data. The app shows safe task metadata in read-only admin pages. Run failures store stable codes. Payload and lease fields are excluded from admin. Audit writes use application services and correlate by UUID. Local database access remains privileged.

No production credential is required. The example database password is for isolated local development. Django generates an ephemeral signing key by default, so recreating the web process invalidates signed sessions. A stable local DJANGO_SECRET_KEY can be supplied in the ignored .env. Production security, approvals, budget reservations and customer data processing are outside P1.
