import pytest


@pytest.mark.django_db  # loading the module runs the startup check
def test_wsgi_application_is_callable():
    from mfb.wsgi import application

    assert callable(application)
