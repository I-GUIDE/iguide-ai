# The egress proxy (gateway G2): Squid from Debian, configured by gateway/egress/policy.py.
# Built from the repository root:  docker build -f gateway/egress/image/Dockerfile -t iguide-egress .
# No pip: the helpers and the entrypoint use the standard library only, and the address rule is
# agent_runtime/public_data_tools.py itself (its imports are standard library), copied beside them.
# Users' keys (step 4, stage 294) are opened with Debian's python3-cryptography, by key_helper.py.
FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends squid-openssl python3 python3-cryptography openssl ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY gateway/egress/policy.py gateway/egress/image/auth_helper.py gateway/egress/image/caps_helper.py gateway/egress/image/allow_helper.py gateway/egress/image/entrypoint.py gateway/egress/keys.py gateway/egress/image/key_helper.py /opt/egress/
COPY agent_runtime/public_data_tools.py /opt/egress/public_data_tools.py
COPY gateway/own_secrets.py /opt/egress/own_secrets.py
# The deployment's profile, which holds the network level and the caps (stage 365), where own_secrets
# imports it and where it looks for the profiles.
COPY agent_runtime/plugins/profile.py /opt/egress/agent_runtime/plugins/profile.py
COPY deploy/profiles/ /opt/egress/deploy/profiles/
EXPOSE 3128
# Started with its own two secrets and no other service's (stage 338): compose gives it all of
# gateway.env, and untrusted code connects to this container.
ENTRYPOINT ["python3", "/opt/egress/own_secrets.py", "egress-proxy", "python3", "/opt/egress/entrypoint.py"]
