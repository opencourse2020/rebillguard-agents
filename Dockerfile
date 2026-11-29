FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
WORKDIR /app
COPY requirements.txt .
RUN --mount=type=secret,id=ca,target=/run/secrets/ca if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; pip install --no-cache-dir --require-hashes -r requirements.txt
RUN useradd --create-home raos
COPY --chmod=u=rwX,go=rX . .
USER raos
ENV PYTHONDONTWRITEBYTECODE=1
