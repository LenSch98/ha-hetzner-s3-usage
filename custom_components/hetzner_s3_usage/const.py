"""Constants for Hetzner S3 Usage."""

from datetime import timedelta

DOMAIN = "hetzner_s3_usage"
UPDATE_INTERVAL = timedelta(hours=6)

CONF_ACCESS_KEY = "access_key"
CONF_SECRET_KEY = "secret_key"
CONF_BUCKETS = "buckets"  # list of "<location>/<bucket>"

CONF_BASE_HOUR = "base_hour"
CONF_BASE_CAP = "base_cap"
CONF_STORAGE_TB_HOUR = "storage_tb_hour"
CONF_VAT = "vat"

# Net prices in EUR from https://www.hetzner.com/storage/object-storage/pricing/ (2026-12-28)
DEFAULT_PRICES = {
    CONF_BASE_HOUR: 0.0104,
    CONF_BASE_CAP: 6.49,
    CONF_STORAGE_TB_HOUR: 0.0087,
    CONF_VAT: 19.0,
}
