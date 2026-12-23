# khajana, as a container that is not root. The settings come from the environment: python -m khajana lists them.
FROM python:3.13-slim-trixie
RUN useradd --uid 10001 --create-home khajana && install -d -o khajana /var/lib/khajana
WORKDIR /srv/khajana
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY khajana khajana
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001
ENTRYPOINT ["python", "-m", "khajana"]
CMD ["serve"]
