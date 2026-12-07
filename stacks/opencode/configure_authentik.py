"""Idempotently configure Authentik Proxy Provider (Forward Auth, single app)
for OpenCode Web UI (https://opencode.home.example.com) and bind it to the Embedded Outpost.

Run inside authentik-server:
  docker exec -i authentik-server ak shell < stacks/opencode/configure_authentik.py
"""

from authentik.core.models import Application
from authentik.flows.models import Flow
from authentik.outposts.models import Outpost
from authentik.providers.proxy.models import ProxyMode, ProxyProvider

authz_flow = Flow.objects.get(slug="default-provider-authorization-implicit-consent")
inval_flow = Flow.objects.get(slug="default-provider-invalidation-flow")

provider, created = ProxyProvider.objects.update_or_create(
    name="OpenCode",
    defaults={
        "authorization_flow": authz_flow,
        "invalidation_flow": inval_flow,
        "external_host": "https://opencode.home.example.com",
        "mode": ProxyMode.FORWARD_SINGLE,
        "access_token_validity": "hours=24",
    },
)
provider.set_oauth_defaults()
provider.save()

app, _ = Application.objects.update_or_create(
    slug="opencode",
    defaults={
        "name": "OpenCode",
        "provider": provider,
        "meta_launch_url": "https://opencode.home.example.com",
    },
)

outpost = Outpost.objects.get(managed="goauthentik.io/outposts/embedded")
outpost.providers.add(provider)
outpost.save()

print(f"Configured Authentik ProxyProvider OpenCode (pk={provider.pk}, mode={provider.mode}, created={created}) on Embedded Outpost.")
