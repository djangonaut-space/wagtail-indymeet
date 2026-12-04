# Sign-in and account security

Logging in, signing up, confirming emails, resetting passwords, two-factor
authentication and GitHub sign-in are handled by
[django-allauth](https://docs.allauth.org/). How those work is in allauth's
documentation and in ``indymeet/settings.py``.

This page is for the people running the site. It covers what has to be done
by hand: setting up GitHub sign-in for an environment and helping someone who
is stuck with their account. It also notes what to check if the proxy in front
of the app changes.

## Setting up GitHub sign-in

The "Continue with GitHub" button only appears when the environment has the
credentials of a GitHub OAuth app. Each environment needs its own app because
an OAuth app has a single callback URL.

1. On GitHub, open the organization's **Settings › Developer settings › OAuth Apps**
   and click **New OAuth app**. See GitHub's documentation:
   [Creating an OAuth app](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/creating-an-oauth-app).
2. Set **Homepage URL** to the site's address, such as ``https://staging.djangonaut.space``.
3. Set **Authorization callback URL** to that address followed by
   ``/accounts/github/login/callback/``, such as
   ``https://staging.djangonaut.space/accounts/github/login/callback/``.
4. Register the app, then generate a client secret. GitHub only shows it once.
5. Set both values on the server:

   ```
   # Staging
   dokku config:set staging GITHUB_OAUTH_CLIENT_ID="..." GITHUB_OAUTH_CLIENT_SECRET="..."

   # Production
   dokku config:set djangonaut-space GITHUB_OAUTH_CLIENT_ID="..." GITHUB_OAUTH_CLIENT_SECRET="..."
   ```

To try it locally, create an app for the address you browse the site at, such
as ``http://localhost:8000``, and put the two variables in your ``.env`` file.

## Helping someone with their account

### Their confirmation email never arrives

Nobody can apply to a session until their email is confirmed. **Resend Email**
on their profile sends another one, but not within three minutes of the last.
If it still doesn't reach them, a superuser can confirm the address for them:
in the Django admin, open **Email addresses**, select theirs and run **Mark
selected email addresses as verified**.

### Continuing with GitHub says "An account already exists with this email address"

They already have an account with a password and haven't connected GitHub to
it. GitHub sign-in is tied to an account by connecting it, never by matching
email addresses. They need to log in with their password, then use
**Manage GitHub sign-in** on their profile.

### They signed up with GitHub and lost access to it

Their account has no password. The **Forgotten your password?** link on the
login page lets them set one.

### They lost their authenticator app and recovery codes

They can't get in on their own, and resetting the password doesn't remove the
need for a code. Once you're sure you're talking to the owner of the account,
a superuser can reset it:

1. In the Django admin, go to **MFA › Authenticators** and search for their
   username or email.
2. Delete their authenticator. Their recovery codes are removed with it.

They can then log in with their password and set up two-factor authentication
again.

## Staff accounts

Two-factor authentication is optional, except that staff and superusers have
to set it up before they can use ``/django-admin/`` or ``/admin/``. They're
sent to the setup page when they first try. This is switched off when
``DEBUG`` is on, so local development isn't affected.

## Rate limits and the proxy

allauth limits how often one IP address can try to log in, sign up or reset a
password. Past the limit, people get a "429 Too Many Requests" page or a "too
many failed login attempts" error for a few minutes.

The app only ever sees requests coming from the reverse proxy, so it takes the
visitor's address from the ``X-Forwarded-For`` header the proxy sets. That is
``ALLAUTH_TRUSTED_PROXY_COUNT`` in ``indymeet/settings.py``. If the proxies in
front of the app change, check that setting. With a wrong value every visitor
can end up sharing one limit, which locks people out when the site is busy.
