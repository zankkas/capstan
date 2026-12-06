# Contributing to Capstan

- `ROADMAP.md` tracks slices and verification evidence. A slice is done when its
  "Verified by" criterion is observed, not merely written.
- Run the offline suite with an isolated home before committing:

```sh
HOME=/tmp/capstan-ci python3 -m unittest discover -s tests -v
bin/capstan secrets --scan
```

- Keep all shipped files, tests, and engine patches free of personal paths,
  emails, and credentials. Patch series commits use `capstan <noreply@localhost>`.
