"""One way to call third-party services: short timeouts, one retry, driver-friendly errors."""

import logging
from urllib.parse import urlencode

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from ..errors import ServiceBusy, TripError

logger = logging.getLogger(__name__)
TIMEOUT_SECONDS = (5, 15)

# By default urllib3 sleeps for as long as a 429 answer asks, up to a minute. The driver is told instead.
_retry = Retry(
    total=1,
    backoff_factor=0.5,
    status_forcelist=(502, 503, 504),
    respect_retry_after_header=False,
    raise_on_status=False,
)
_session = requests.Session()
_session.headers["User-Agent"] = "weather-truck-routing/1.0"
_session.mount(
    "https://",
    HTTPAdapter(pool_maxsize=16, max_retries=_retry),
)


def get_json(
    url: str,
    params: dict,
    error: type[TripError],
    message: str,
    *,
    busy_message: str,
    accept: tuple[int, ...] = (200,),
):
    """Returns the JSON body. Raises `error` when the service fails, and `ServiceBusy` past its limit."""
    try:
        # Plain commas: encoding them would triple their size in long lists of coordinates.
        response = _session.get(url, params=urlencode(params, safe=","), timeout=TIMEOUT_SECONDS)
        if response.status_code == 429:
            logger.warning("%s: rate limited", error.__name__)
            raise ServiceBusy(busy_message)
        if response.status_code not in accept:
            # The URL is left out: it can hold an API key and the driver's addresses.
            logger.warning("%s answered %s: %.200s", error.__name__, response.status_code, response.text)
            raise error(message)
        return response.json()
    except (requests.RequestException, ValueError) as cause:
        logger.warning("%s: %s", error.__name__, type(cause).__name__)
        raise error(message) from cause
