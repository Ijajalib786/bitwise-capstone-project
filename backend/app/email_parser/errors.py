class EmailParseError(Exception):
    """The input has nothing usable in it.

    The message is written for the person who submitted it, so it is safe to show in the UI.
    It never contains parts of the email itself.
    """
