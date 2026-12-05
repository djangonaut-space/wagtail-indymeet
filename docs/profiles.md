# Public Profiles

People fill in their public profile from **Profile → Public Profile → Update** (`/accounts/profile/public/`). Every field is optional:

- Pronouns and profile photo
- X, Mastodon and Bluesky handles
- LinkedIn, website and blog URLs

Handles can be entered as a handle or a profile URL. `UserProfile.clean` normalizes them (see `accounts/social.py`), so the admin and the site store the same form:

| Field | Stored as |
|---|---|
| X | `name` |
| Mastodon | `@name@server` |
| Bluesky | `name.bsky.social` |

## Sharing choices

Two settings record consent:

- **Share my information** (`sharing_preference`): whether Djangonaut Space may feature the person in blog posts, social media posts, conference talks and videos about Djangonaut Space or Django. Defaults to *Ask before sharing*.
- **Profile visibility** (`profile_visibility`): who can see the profile on the site: everyone, community members only, or no one. Defaults to *Only to Djangonaut Space community members*, which matches what team pages already show.

A profile that isn't shared at all can't also allow sharing in content. The form reports this on the field, and the `private_profile_not_shareable` database constraint enforces it everywhere else.

The site doesn't enforce profile visibility yet. Pages that show profile details should check it before adding new places that do.

## Exports

The user, user profile and session membership CSV exports in the admin include the profile columns, the full profile photo URL and the readable labels of both sharing choices. The columns are defined once in `accounts/resources.py`. Check the sharing preference before featuring anyone from an export.
