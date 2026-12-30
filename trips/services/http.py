import logging
from urllib.parse import urlencode

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from ..errors import ServiceBusy, TripError

logger = logging.getLogger(__name__)
TIMEOUT_SECONDS = (5, 15)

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
    try:
        response = _session.get(url, params=urlencode(params, safe=","), timeout=TIMEOUT_SECONDS)
        if response.status_code == 429:
            logger.warning("%s: rate limited", error.__name__)
            raise ServiceBusy(busy_message)
        if response.status_code not in accept:
            logger.warning("%s answered %s: %.200s", error.__name__, response.status_code, response.text)
            raise error(message)
        return response.json()
    except (requests.RequestException, ValueError) as cause:
        logger.warning("%s: %s", error.__name__, type(cause).__name__)
        raise error(message) from cause
