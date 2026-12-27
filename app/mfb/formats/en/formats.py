"""English dates in the international form, instead of Django's American one (LOC-006).

Django's own formats hold for everything that is not here, and for Czech.
"""

DATE_FORMAT = "j F Y"
TIME_FORMAT = "H:i"
DATETIME_FORMAT = "j F Y, H:i"
