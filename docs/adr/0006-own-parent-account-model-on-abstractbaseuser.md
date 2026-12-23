---
status: accepted
date: 2026-12-23
---

# Own parent account model on AbstractBaseUser

Parents sign in with a case-insensitive name and a password; all have the same
rights and there is no email (web-spec Part II, section 6). Our user model
`ParentAccount` extends Django's `AbstractBaseUser` and holds only what that
needs: both names, the Argon2id hash, the count of failed sign-ins and the lock.
We chose it before any account exists, because replacing the user model later
means rewriting live tables by hand.

## Considered Options

- Django's default `User` — rejected: brings email, staff and superuser flags
  that the bank must not have, and case-sensitive names.
- No `django.contrib.auth` at all — rejected: we would write session sign-in and
  password hashing calls ourselves, the code where mistakes cost most.
- `PermissionsMixin` on our model — rejected: roles are not distinguished.

## Consequences

- `argon2-cffi` is a runtime dependency; Argon2id is the only hasher and a
  database constraint refuses any other value. A new hasher needs a migration.
- Django creates its permission and group tables and fills in its default
  permissions. The app never reads them.
- Throttling, case folding and write mode are our code; Django has none of them.

## References

- [Django: specifying a custom user model](https://docs.djangoproject.com/en/6.1/topics/auth/customizing/#specifying-a-custom-user-model)
