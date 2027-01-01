# 0002: Stable identity across profile edits

## Context

Search Profiles were identified by the `(email, position, location)` triple, which keyed the `users` row, `SentEmail` dedupe, and digest unsubscribe links. Editing role or location therefore looked like a new identity: sent history would detach, old jobs would resend, and delivered unsubscribe links would stop resolving.

## Decision

A Search Profile's UUID `id` is its stable identity. New digest unsubscribe links target `?sub=<user_id>`. Legacy `(email, position, location)` links still resolve, live profile first, then `search_profile_aliases`, whose unique key on `(email, position, location)` maps a pre-edit triple to its profile. An alias is recorded only when `position` or `location` changes; edits to skills, job type, education, experience, or country code record none.

`SentEmail` keeps its composite key `(email, job_url, position, location)`. On role or location change, matching rows for that email are re-keyed from the old pair to the new pair, deleting the old row on collision. Existing `job_matches` stay attached by `user_id`; the next daily scan uses the edited fields. Editing into another live profile of the same Account with the same resulting triple is rejected with 409, both profiles untouched. `DELETE /user` accepts a `user_id` or legacy triple and always returns the same 200 response; it removes the profile, its matches, and aliases, keeps `SentEmail`, and revokes sessions when the Account's last profile is removed.

Rejected: treating a role or location edit as a new profile, or keeping the triple as identity, because it detaches sent history, resends old jobs, and breaks old unsubscribe links. Also rejected: swapping `SentEmail` to a `(profile_id, job_url)` primary key with a backfill, since re-keying preserves dedupe without a primary key migration.

## Consequences

Old unsubscribe emails keep working through aliases. Edits do not resend old matches; matches are retained and the next scan applies the edits. Profile id unsubscribe links are bearer capabilities that reveal no account data. The alias table and unique constraint pin legacy resolution, and tests cover the migration, re-keying, and alias behavior. Repeated edits repoint the alias for each retired triple, and collision rules apply on every edit.
