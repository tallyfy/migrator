"""The keys that somebody puts into the environment or into a .env file."""

import os


def trim_keys() -> None:
    """Take the spaces and line breaks off both ends of each key.

    They come along when a key is copied. `requests` refuses such a key for a header, and
    the text of that error has the key in it, so it would end up in the log.
    """
    for name, value in list(os.environ.items()):
        if name.endswith(('_KEY', '_TOKEN', '_SECRET', '_CLIENT_ID')):
            os.environ[name] = value.strip()
