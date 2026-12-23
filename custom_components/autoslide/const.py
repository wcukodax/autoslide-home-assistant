"""Constants for the Autoslide integration."""

from datetime import timedelta

DOMAIN = "autoslide"
MANUFACTURER = "Autoslide"

CONF_REFRESH_TOKEN = "refresh_token"
CONF_DEVICE_ID = "device_id"

# The websocket pushes changes. Polling only covers anything it missed.
UPDATE_INTERVAL = timedelta(minutes=5)
