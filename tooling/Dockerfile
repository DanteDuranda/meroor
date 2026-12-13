# Eszközkonténer: a hostra csak Docker és egy POSIX shell kell.
# Minden eszköz a saját kiadójának image-éből jön, digesttel rögzítve.
FROM aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 AS trivy
FROM ghcr.io/opentofu/opentofu:1.13.11-minimal@sha256:e7cb7de7e0da44750e7023987ce7a9792c32965a538d21427dce33015fdb607e AS tofu
FROM alpine/helm:4.3.3@sha256:7a67b35df96f2ebc295072d4748a82853224c8ea70eed5aaddc107482d0589ba AS helm
FROM ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f AS gitleaks
FROM ghcr.io/yannh/kubeconform:v0.8.0@sha256:faffaf43f95aa6425306e1ab8d6fcad72acb9049158f38e574c085ea1ec0f64e AS kubeconform
FROM rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667 AS actionlint
FROM prom/prometheus:v3.17.0@sha256:a6f2ddb4d32d78318cb4b13444db5bc15121785be19b74599ae1067a9a20761c AS prometheus
FROM registry.k8s.io/kubectl:v1.36.4@sha256:b8d523e7b8cdc5e3caa0f8891ee9f504abf137dec786e6e0ddd33e4f272c2f13 AS kubectl

FROM docker:29-cli@sha256:7033d6e9290fd5ef08d3844decb87257ec87670a62865d5be57f8fa10bbb3a08
RUN apk add --no-cache ca-certificates curl git python3 py3-yaml
ARG TARGETARCH
RUN case "$TARGETARCH" in \
      amd64) sum=aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d ;; \
      arm64) sum=20022bee6cfcd5086cb7234d218e3454e6090022f2a8f55d1fa7fcf42c3867a2 ;; \
      *) echo "nem támogatott architektúra: $TARGETARCH" >&2; exit 1 ;; \
    esac \
 && curl -fsSL -o /usr/local/bin/kind "https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-$TARGETARCH" \
 && echo "$sum  /usr/local/bin/kind" | sha256sum -c - \
 && chmod +x /usr/local/bin/kind
COPY --from=trivy /usr/local/bin/trivy /usr/local/bin/
COPY --from=tofu /usr/local/bin/tofu /usr/local/bin/
COPY --from=helm /usr/bin/helm /usr/local/bin/
COPY --from=gitleaks /usr/bin/gitleaks /usr/local/bin/
COPY --from=kubeconform /kubeconform /usr/local/bin/
COPY --from=actionlint /usr/local/bin/actionlint /usr/local/bin/
COPY --from=prometheus /bin/promtool /usr/local/bin/
COPY --from=kubectl /bin/kubectl /usr/local/bin/
ENV TRIVY_CACHE_DIR=/cache/trivy TF_PLUGIN_CACHE_DIR=/cache/tofu HELM_CACHE_HOME=/cache/helm \
    TRIVY_DISABLE_VEX_NOTICE=true TRIVY_SKIP_VERSION_CHECK=true \
    KUBECONFIG=/work/.local/kubeconfig PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN git config --system safe.directory '*' && mkdir -p /cache/tofu
WORKDIR /work
ENTRYPOINT ["python3", "/work/tooling/lab.py"]
