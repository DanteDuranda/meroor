# Csak olvasható Git-szerver a laborhoz; írni az eszközkonténer tud, a közös köteten át.
FROM alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f
RUN apk add --no-cache git git-daemon && git config --system safe.directory '*'
USER 65534:65534
CMD ["git", "daemon", "--reuseaddr", "--export-all", "--base-path=/srv/git", "/srv/git"]
