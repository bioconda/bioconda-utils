[![CircleCI](https://circleci.com/gh/bioconda/bioconda-utils/tree/master.svg?style=shield)](https://circleci.com/gh/bioconda/bioconda-utils/tree/master)
[![Gitter](https://badges.gitter.im/bioconda/bioconda-recipes.svg)](https://gitter.im/bioconda/Lobby?utm_source=badge&utm_medium=badge&utm_campaign=pr-badge)

![](https://raw.githubusercontent.com/bioconda/bioconda-recipes/master/logo/bioconda_monochrome_small.png
 "Bioconda")

`bioconda-utils` is a set of utilities for building and managing
[bioconda](https://github.com/bioconda/bioconda-recipes) recipes.

Since `bioconda-utils` is tightly coupled to `bioconda-recipes`, it is
strongly recommended that `bioconda-utils` be set up and used according to the
instructions at https://bioconda.github.io/contributor/index.html. This will
ensure that your local setup matches that used to build recipes in GitHub
Actions as closely as possible.

However, if you would like to test in a standalone manner or help develop
bioconda-utils, you can use the respective Pixi tasks defined in
[`pixi.toml`](pixi.toml). You will need
[an installation of `pixi`](https://pixi.prefix.dev/latest/installation/).
Then, you can install the current `bioconda-utils` version in your local folder
into the `dev` environment, by
[running](https://pixi.prefix.dev/latest/reference/cli/pixi/run/) the `install`
task:

```bash
pixi run install
```

To then run `bioconda-utils` from anywhere, start a
[`pixi` shell](https://pixi.prefix.dev/latest/reference/cli/pixi/shell/) with
that environment activated:

```bash
pixi shell -e dev
```

See the help for the `bioconda-utils` command-line interface for details:

```bash
bioconda-utils -h
```

Alternatively, you can also globally install `bioconda-utils`, adding it to
your user's `$PATH`, with the `global-install` task:

```bash
pixi run global-install
```

Or use the Just wrappers around the Pixi tasks:

```bash
just global-install
```

Container builds require Docker Engine 25 or newer (Docker API 1.44). Older
docker daemons are unsupported.

Docker builds use the image tag matching the leading `X.Y.Z` of the installed
version, including development versions (for example, `5.1.1.dev189` uses
`quay.io/bioconda/bioconda-utils-build-env-cos7:5.1.1`). A matching local image
is reused; otherwise the published image is pulled. If that image is not yet
published, build it from this checkout:

```bash
just docker-image
```

The recipe tags the image with that same version so `build --docker` and Linux
`handle-merged-pr --fallback build` can use it. It defaults to the Docker
daemon's platform. To build for another supported platform, use
`just docker-image linux/arm64` or `just docker-image linux/amd64`
(cross-platform builds require emulation). Rebuild when you need checkout or
dependency changes reflected inside the container. `--build-image` only
customizes an existing image and does not replace this step. An explicit
`--docker-base-image` or `BUILD_ENV_IMAGE` overrides the default.

To update selected recipes, pass the recipe collection root and select
packages:

```bash
bioconda-utils autobump ./recipes --packages samtools
```

Autobump updates upstream versions and checksums and checks whether pinning
changes require rebuilding. Historical version subdirectories are excluded by
default; pass `--exclude-subrecipes never` to include them, or enable an
individual subrecipe with `extra.autobump.enable: true`.

Downloads and metadata are cached under the platform's user cache directory
(`$XDG_CACHE_HOME/bioconda-utils`, falling back to
`~/.cache/bioconda-utils` on Linux, `~/Library/Caches/bioconda-utils` on
macOS). Repodata is refreshed after eight hours; upstream HTTP responses are
revalidated against the server and pruned after seven days. Caches are shared
between concurrent commands, are safe to delete, and local `file://` channels
are always read afresh. `build`, `lint`, `update-pinning`, and `autobump`
accept `--cache DIRECTORY` to choose a shared root for all application caches and
`--refresh-repodata` to refresh entries needed by the current run. Targeted
package queries use shards when available, with indexes refreshed after fifteen
minutes and SQLite repodata as fallback. Full repodata downloads prefer
`repodata.json.zst`, with progress measured in compressed bytes, and fall back
to JSON if the compressed file is unavailable. Decompression and SQLite
indexing have separate status indicators. Repodata, recipe graphs, upstream
downloads, API lookups, and rattler-build use internal subdirectories under
that shared root.
`--cache` now takes a directory; the old filename-prefix and pickle cache
formats and the separate `--repodata-cache` option are no longer supported.

Lint batches metadata requests for the selected recipes before running checks.
For each channel/platform, fresh cached full repodata is reused first. Otherwise,
fewer than 128 distinct uncached shards are downloaded concurrently (up to four
connections per host); larger batches fetch full repodata. Cached shards,
repeated package names, and packages sharing a shard do not increase this count.
The cutoff is a heuristic: use `pixi run python scripts/benchmark-repodata.py`
to compare cold-cache strategies with adjustable repository size and latency.

## Repairing Bioconda containers

Preview the last seven days of package builds without writing to Quay.

```bash
bioconda-utils repair-containers --dry-run --since 7d
bioconda-utils repair-containers --dry-run --package multiqc --since 90d
```

The default window is seven days, measured from the Conda package timestamp.
Repeat `--package` to restrict the scan. Use `--refresh-repodata` to bypass
cached repository data. The command reads the embedded recipe from verified
package downloads, so it needs no recipes checkout.

By default, repair reuses existing images, builds and tests missing images for
all eligible platforms, and publishes manifests. Cross-platform builds require
Docker configured with emulation such as QEMU. Repeat `--platform` to select
which platforms to repair.

To split native builds across CI runners, stage images in parallel and publish
manifests once both jobs finish.

```bash
# On the amd64 runner
bioconda-utils repair-containers --images-only --platform linux-64 --since 7d

# On the arm64 runner
bioconda-utils repair-containers --images-only --platform linux-aarch64 --since 7d

# On either runner after both uploads finish
bioconda-utils repair-containers --manifests-only --since 7d
```

Writes require Quay credentials or `--use-existing-auth`. Only run
image builds on workers suitable for executing package tests. Noarch packages
target amd64 and opt into arm64 via recipe metadata. The infrastructure package
`bioconda-repodata-patches` and unsupported build strings are excluded.

The newest build number wins independently for each platform and variant.
Each exact conda build is published at its own image ref
(`<name>:<version>--<build>`) and at a multi-arch ref (`<name>:<version>`,
plus a variant prefix where relevant). Exact-build refs are immutable; the
multi-arch ref is a floating tag that moves to the newest build number when
one appears (for example, adding `_1` moves `samtools:1.24` from `_0` to `_1`
while `samtools:1.24--<old-hash>_0` stays available). Variants that must
coexist on the same platform need distinct build-string prefixes. For example,
`arrow21h1234567_0` and `arrow22h7654321_0` produce separate multi-arch tags.
Changing only the hash gives both variants the same multi-arch tag.

Repair rejects duplicate build numbers for the newest build of each multi-arch
tag and platform, and for every revision selected for repair. Older revisions
outside the window can still identify an existing digest, even if several
builds share a revision. Repair never rebuilds them. Conflicts, missing required images
and shared digests that cannot be identified as older builds cause a nonzero
exit while independent groups continue. Serialize manifest writers in CI.
