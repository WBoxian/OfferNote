FROM alpine:3.22
RUN apk add --no-cache python3 nodejs g++ openjdk17-jdk
COPY runner.py /opt/runner.py
WORKDIR /tmp
USER 65534:65534
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["python3", "-I", "/opt/runner.py"]
