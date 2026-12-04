# How signing in works

Accounts, logging in and two-factor authentication are handled by [django-allauth](https://docs.allauth.org/). This page describes what people go through, and what to do when someone gets stuck.

## Creating an account

People sign up with a username, an email address and a password, and they have to accept the Code of Conduct. They are logged in straight away and are emailed a link to confirm their address.

Nobody can apply to a session until their email is confirmed. Until then, their profile and the session pages offer to send the email again.

## Logging in

People log in with their username and password. If they forget the password, the login page can email them a link to choose a new one. After several wrong attempts, they have to wait a few minutes before trying again.

The admin sites use this same login page.

## Signing in with GitHub

The login page also offers "Continue with GitHub". The first time someone uses it, they are asked for a username and to accept the Code of Conduct, and an account is created for them without a password. If GitHub has already verified their email, they don't need to confirm it again.

A GitHub account is never matched to an existing account by its email address. Someone who already has an account logs in with their password first, then connects GitHub from their profile. If they try GitHub first, they are told that an account with that email already exists.

## Two-factor authentication

Anyone can turn this on from their profile. They scan a QR code with an authenticator app and are given recovery codes to keep somewhere safe. From then on, logging in asks for a code from the app, whether they used their password or GitHub. A recovery code can be used once in place of the app.

It is optional, with one exception: staff and superusers have to set it up before they can use either admin site. This isn't enforced in local development.

## When someone is stuck

- **They signed up with GitHub and can no longer use it.** "Forgotten your password?" on the login page lets them set a password.
- **They lost their authenticator app and their recovery codes.** Once you are sure it is really them, a superuser can delete their authenticator in the Django admin, under MFA. They can then log in with their password and set it up again.
