# Releasing

Every push runs the self-test on GitHub (the badge at the top of the README). To publish, add a
section at the top of `CHANGELOG.md` such as `## 2.1.0 - unreleased`, then go to
Actions > "Test and release" > Run workflow. It runs the self-test, dates the CHANGELOG
entry, tags `v2.1.0`, and publishes a release with that section as the notes and
`openscad.skill` attached. It refuses to release a version that already exists.

---

[Back to the README](../README.md)
