def test_wsgi_application_is_callable():
    from mfb.wsgi import application

    assert callable(application)
