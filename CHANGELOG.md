# CHANGELOG


## v1.0.0 (2026-12-17)

### Continuous Integration

- Add in auto sync trigger
  ([`8f5381b`](https://github.com/1jamesthompson1/TAIC-smart-tools/commit/8f5381bc370c313cf959c38991c4f5779c35feb1))

Have a github action trigger a sync which will then trigger a deploy

### Features

- Overhaul new version ([#48](https://github.com/1jamesthompson1/TAIC-smart-tools/pull/48),
  [`a2cf33f`](https://github.com/1jamesthompson1/TAIC-smart-tools/commit/a2cf33f7f549a7a1e0b68f386caf1ac9a57fdb04))


## v0.8.3 (2026-07-30)


## v0.8.2 (2026-07-22)


## v0.8.1 (2026-07-13)


## v0.8.0 (2026-07-13)

### Features

- Improve usage log storage and version management handling
  ([#15](https://github.com/1jamesthompson1/TAIC-smart-tools/pull/15),
  [`5f481b2`](https://github.com/1jamesthompson1/TAIC-smart-tools/commit/5f481b226784d8a9da47b584db72c68c5573fff0))

* Update to have better timezone and printing out sas_cmd in the download_vector_db.py function

* Add better conversation chunking

* Change the log storage to be using a azure blob and table combination.

This means that the converstaions are stored as blobs so there is no need to worry about size limits

* Add ing only single conversation loading to save space.

* Add complete and proper trakcing of knowldege searches

Still need to do - Make a usage log notebook - Add in some tetss - Make the print outs conform to
  some standard - Maybe clean up and refactor the code to make it more concise.

* Update the usage logs to be complete and give good quick summary of chat assistant usage and cost

* Add in version management of conversatiosn to allow for changes in the future.

* Update app.py

Co-authored-by: Copilot <175728472+Copilot@users.noreply.github.com>

* Update working_files/README.md

* Fix readme link

* Merge branch 'small-fixes' of https://github.com/1jamesthompson1/TAIC_smart_assistant into
  small-fixes

* Removing summary work as not ready yet
