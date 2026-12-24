from django.urls import path

from web import simulator, views

urlpatterns = [
    path("", views.home, name="home"),
    path("children/<uuid:profile_id>", views.child, name="child"),
    path("children/<uuid:profile_id>/history", views.child_history, name="child-history"),
    path("envelopes/<uuid:envelope_id>", views.envelope, name="envelope"),
    path(
        "envelopes/<uuid:envelope_id>/simulator",
        simulator.envelope_simulator,
        name="envelope-simulator",
    ),
    path("simulator", simulator.simulator, name="simulator"),
    path("healthz", views.healthz, name="healthz"),
    path("settings", views.settings_page, name="settings"),
    path("setup", views.setup, name="setup"),
    path("sign-in", views.sign_in, name="sign-in"),
    path("sign-out", views.sign_out, name="sign-out"),
    path("lock", views.lock, name="lock"),
    path("unlock", views.unlock, name="unlock"),
    path("accounts/new", views.new_account, name="new-account"),
    path("account/password", views.change_password, name="change-password"),
    path("export", views.export, name="export"),
    path("import", views.import_bank, name="import"),
    path("export/file", views.export_file, name="export-file"),
    path("delete-bank", views.delete_bank, name="delete-bank"),
]
