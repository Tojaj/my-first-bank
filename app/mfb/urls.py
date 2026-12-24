from django.urls import path

from web import deposit, rate_changes, rates, simulator, views

urlpatterns = [
    path("", views.home, name="home"),
    path("bank/setup", views.bank_setup, name="bank-setup"),
    path("rate-in-a-year", rates.rate_in_a_year, name="rate-in-a-year"),
    path("children/new", views.new_child, name="new-child"),
    path("children/<uuid:profile_id>", views.child, name="child"),
    path("children/<uuid:profile_id>/history", views.child_history, name="child-history"),
    path("children/<uuid:profile_id>/edit", views.rename_child, name="rename-child"),
    path("children/<uuid:profile_id>/deposit", deposit.deposit, name="deposit"),
    path("children/<uuid:profile_id>/envelopes/new", views.new_envelope, name="new-envelope"),
    path("envelopes/<uuid:envelope_id>", views.envelope, name="envelope"),
    path(
        "envelopes/<uuid:envelope_id>/simulator",
        simulator.envelope_simulator,
        name="envelope-simulator",
    ),
    path("simulator", simulator.simulator, name="simulator"),
    path("envelopes/<uuid:envelope_id>/edit", views.edit_envelope, name="edit-envelope"),
    path("envelopes/<uuid:envelope_id>/rate", rate_changes.envelope_rate, name="envelope-rate"),
    path("healthz", views.healthz, name="healthz"),
    path("settings", views.settings_page, name="settings"),
    path("settings/rate", rate_changes.shared_rate, name="shared-rate"),
    path("settings/schedule", views.change_schedule, name="change-schedule"),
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
