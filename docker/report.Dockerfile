FROM eclipse-temurin:21-jre-noble@sha256:d8c4be3c3bfbb003cf84ce7ad32dd73533cee8f21bd8a0a1f9a38eaddcdfd443 AS extract
ADD https://github.com/allure-framework/allure2/releases/download/2.46.1/allure-2.46.1.tgz /tmp/allure.tgz
RUN printf '%s  %s\n' 37428164f310c8d137cfdd2c3a25d049b233261ddab13e1bd4dfd7627b5cbf8d /tmp/allure.tgz | sha256sum -c - \
    && mkdir -p /opt/allure \
    && tar -xzf /tmp/allure.tgz --strip-components=1 -C /opt/allure

FROM eclipse-temurin:21-jre-noble@sha256:d8c4be3c3bfbb003cf84ce7ad32dd73533cee8f21bd8a0a1f9a38eaddcdfd443
COPY --from=extract /opt/allure /opt/allure
WORKDIR /evidence
ENTRYPOINT ["/opt/allure/bin/allure"]
