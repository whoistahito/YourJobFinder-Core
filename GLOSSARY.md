# Your Job Finder

A job-alert service. An **Account** tracks one or more **Search Profiles**; a daily scan records **Matches** for
each Search Profile, and the **Digest** emails new Matches to it.

## Language

**Account**:
The set of **Search Profiles** that share one email address; the unit of sign-in.
_Avoid_: user, customer

**Search Profile**:
One tracked job search belonging to an **Account**: a role, job type, and location, with its own matching inputs
(skills, experience, education), **Matches**, and alert state.
_Avoid_: subscription, alert, profile (unqualified)

**Match**:
A job posting recorded for a **Search Profile** by the daily scan, with a state of New, Saved, or Archived.
_Avoid_: job, result, listing

**Digest**:
The daily email that delivers a **Search Profile**'s new **Matches**.
_Avoid_: alert email, notification

**Digest pause**:
A user-set switch on a **Search Profile** that stops its **Digest** without deleting the profile or its
**Matches**.
_Avoid_: unsubscribe, pause account

**Admin pause**:
An administrator-set switch on a **Search Profile** that stops its **Digest** and daily scan, separate from
**Digest pause**.
_Avoid_: unsubscribe
