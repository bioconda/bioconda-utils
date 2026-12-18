# Changelog

## [6.1.1](https://github.com/bioconda/bioconda-utils/compare/v6.1.0...v6.1.1) (2026-12-17)


### Bug Fixes

* clarify repair-containers time window ([#1191](https://github.com/bioconda/bioconda-utils/issues/1191)) ([6ad26ab](https://github.com/bioconda/bioconda-utils/commit/6ad26ab0cef9065efd08f8265880050bb0fe3f80))
* ensure Quay repositories are public before publishing manifests ([#1190](https://github.com/bioconda/bioconda-utils/issues/1190)) ([8448c1e](https://github.com/bioconda/bioconda-utils/commit/8448c1ebf4ee6540723ce7af2c692d3c774af6be))

## [6.1.0](https://github.com/bioconda/bioconda-utils/compare/v6.0.0...v6.1.0) (2026-12-15)


### Features

* repair missing Bioconda container images and manifests ([#1185](https://github.com/bioconda/bioconda-utils/issues/1185)) ([cc5751d](https://github.com/bioconda/bioconda-utils/commit/cc5751db7eb2e10092b63e8f7f1a45706fef9acb))
* validate build strings for multi-arch manifests ([#1172](https://github.com/bioconda/bioconda-utils/issues/1172)) ([c9f6ecf](https://github.com/bioconda/bioconda-utils/commit/c9f6ecfb682d12b7c11c68d1c6bec1c150ed2846))


### Bug Fixes

* **lint:** report misplaced ignore_run_exports ([#1184](https://github.com/bioconda/bioconda-utils/issues/1184)) ([86328d7](https://github.com/bioconda/bioconda-utils/commit/86328d7730b674b939ef824bbf319aeb4f238a88))

## [6.0.0](https://github.com/bioconda/bioconda-utils/compare/v5.4.4...v6.0.0) (2026-12-12)


### ⚠ BREAKING CHANGES

* Remove --mulled-build-and-test, --presolved-mulled-build-and-test and --no-presolved-mulled-build-and-test. Use --container-test for tests, --container-build for reusable images or --container-export DIR for CI archives.

### Features

* separate container testing, building and exporting ([#1182](https://github.com/bioconda/bioconda-utils/issues/1182)) ([437ea10](https://github.com/bioconda/bioconda-utils/commit/437ea10a3c451b4b6b62b690d0c85ffc719b4592))

## [5.4.4](https://github.com/bioconda/bioconda-utils/compare/v5.4.3...v5.4.4) (2026-12-11)


### Bug Fixes

* use Rattler for Docker runtime dependency resolution ([#1179](https://github.com/bioconda/bioconda-utils/issues/1179)) ([a4228be](https://github.com/bioconda/bioconda-utils/commit/a4228be56869379f8910c0435ac660a856be7db2))

## [5.4.3](https://github.com/bioconda/bioconda-utils/compare/v5.4.2...v5.4.3) (2026-12-11)


### Bug Fixes

* keep Anaconda upload tokens out of logs ([#1178](https://github.com/bioconda/bioconda-utils/issues/1178)) ([254bb97](https://github.com/bioconda/bioconda-utils/commit/254bb97374b6cd1fb089fab46fbf60907e749fbe))

## [5.4.2](https://github.com/bioconda/bioconda-utils/compare/v5.4.1...v5.4.2) (2026-12-09)


### Bug Fixes

* various rattler related fixes ([#1170](https://github.com/bioconda/bioconda-utils/issues/1170)) ([2152bd2](https://github.com/bioconda/bioconda-utils/commit/2152bd2bdecbe1136f82c3167fd05aee8cc575ed))

## [5.4.1](https://github.com/bioconda/bioconda-utils/compare/v5.4.0...v5.4.1) (2026-12-06)


### Bug Fixes

* various fixes and improvements for rattler-build backend and general logging ([#1161](https://github.com/bioconda/bioconda-utils/issues/1161)) ([31cd68d](https://github.com/bioconda/bioconda-utils/commit/31cd68dafbfcd2b40aabadaf81acf9ff9f013829))

## [5.4.0](https://github.com/bioconda/bioconda-utils/compare/v5.3.1...v5.4.0) (2026-12-05)


### Features

* bump deps 12-4-2026 ([#1163](https://github.com/bioconda/bioconda-utils/issues/1163)) ([b37fc2f](https://github.com/bioconda/bioconda-utils/commit/b37fc2f4e30e7a4a543e5e38ddfcdd885af24568))


### Bug Fixes

* keep bulk builds running after recipe render failures ([#1154](https://github.com/bioconda/bioconda-utils/issues/1154)) ([223daee](https://github.com/bioconda/bioconda-utils/commit/223daeeeb3d2eb0ea2d932648d70acd2ed1333c5))

## [5.3.1](https://github.com/bioconda/bioconda-utils/compare/v5.3.0...v5.3.1) (2026-12-03)


### Bug Fixes

* after successful build in container, chown selectively to avoid that packages where the build process has insufficient permissions (and which have not been built during this run) are chowned ([#1156](https://github.com/bioconda/bioconda-utils/issues/1156)) ([780f46e](https://github.com/bioconda/bioconda-utils/commit/780f46e009e0faf5a77ae1b99e4430157766c1e6))

## [5.3.0](https://github.com/bioconda/bioconda-utils/compare/v5.2.0...v5.3.0) (2026-11-02)


### Features

* use shards, replace deprecated things ([#1135](https://github.com/bioconda/bioconda-utils/issues/1135)) ([6ac78a4](https://github.com/bioconda/bioconda-utils/commit/6ac78a4c135d889bcf6b1c4eef34b6db57dea1dc))

## [5.2.0](https://github.com/bioconda/bioconda-utils/compare/v5.1.0...v5.2.0) (2026-10-28)


### Features

* bump deps 10-13-2026 ([#1142](https://github.com/bioconda/bioconda-utils/issues/1142)) ([2515e75](https://github.com/bioconda/bioconda-utils/commit/2515e7546275d105ba91eb69fa3b3afbf623bcaf))


### Bug Fixes

* adopt modern async features ([#1136](https://github.com/bioconda/bioconda-utils/issues/1136)) ([cc7b0e3](https://github.com/bioconda/bioconda-utils/commit/cc7b0e39904376f7953c5dbd17a53da2fbfdff9b))


### Performance Improvements

* bump conda and rattler-build dependencies ([#1145](https://github.com/bioconda/bioconda-utils/issues/1145)) ([180e2ae](https://github.com/bioconda/bioconda-utils/commit/180e2ae0dcbb106d6c69f290a49d6130324564b0))

## [5.1.0](https://github.com/bioconda/bioconda-utils/compare/v5.0.0...v5.1.0) (2026-10-05)


### Features

* add caching support and missing CI features ([#1129](https://github.com/bioconda/bioconda-utils/issues/1129)) ([baa4b6f](https://github.com/bioconda/bioconda-utils/commit/baa4b6f78918537f8dfcd83118c320a51e753a27))
* Add Support for Rattler-Build Build Backend ([#1127](https://github.com/bioconda/bioconda-utils/issues/1127)) ([060c844](https://github.com/bioconda/bioconda-utils/commit/060c844e8232c4d30670fa221bbb959067d7fef8))


### Bug Fixes

* fix pixi env mixup ([#1133](https://github.com/bioconda/bioconda-utils/issues/1133)) ([560bb40](https://github.com/bioconda/bioconda-utils/commit/560bb40458946e4c8302a2b5fed448c0abc3a31f))

## [5.0.0](https://github.com/bioconda/bioconda-utils/compare/v4.5.0...v5.0.0) (2026-08-31)


### ⚠ BREAKING CHANGES

* migrate CLI dispatch from argh to typer ([#1125](https://github.com/bioconda/bioconda-utils/issues/1125))
* adjust linting to new outputs structure ([#1086](https://github.com/bioconda/bioconda-utils/issues/1086))

### Features

* adjust linting to new outputs structure ([#1086](https://github.com/bioconda/bioconda-utils/issues/1086)) ([4bfa874](https://github.com/bioconda/bioconda-utils/commit/4bfa8742e982b40e9c0312517a27c124435f8a32))
* multi platform biocontainers ([#1115](https://github.com/bioconda/bioconda-utils/issues/1115)) ([ee49ad7](https://github.com/bioconda/bioconda-utils/commit/ee49ad7945cc7aa783485517d6656897ef4a8137))


### Bug Fixes

* leaky tests ([#1123](https://github.com/bioconda/bioconda-utils/issues/1123)) ([6662af4](https://github.com/bioconda/bioconda-utils/commit/6662af4e2d9738c226f09d71b69725d4ce49732d))
* platform detection ([#1116](https://github.com/bioconda/bioconda-utils/issues/1116)) ([de55635](https://github.com/bioconda/bioconda-utils/commit/de55635ccfaf48f933a431a9a9e8f03ccdf8f2f5))
* retry on flaky CDN PayloadError ([#1120](https://github.com/bioconda/bioconda-utils/issues/1120)) ([00c8ff0](https://github.com/bioconda/bioconda-utils/commit/00c8ff06cc3e6be809ef1ee07c4cc9019655c8d5))


### Documentation

* showcase more pixi usage details ([#1124](https://github.com/bioconda/bioconda-utils/issues/1124)) ([9c9d915](https://github.com/bioconda/bioconda-utils/commit/9c9d91591f3ed5a623c2d2793684dbfabedb234c))


### Miscellaneous Chores

* migrate CLI dispatch from argh to typer ([#1125](https://github.com/bioconda/bioconda-utils/issues/1125)) ([0ec20a3](https://github.com/bioconda/bioconda-utils/commit/0ec20a39b8cada27457d7880a842ef7ca623f54a))

## [4.5.0](https://github.com/bioconda/bioconda-utils/compare/v4.4.1...v4.5.0) (2026-05-28)


### Features

* migrate images from bioconda-containers ([#1109](https://github.com/bioconda/bioconda-utils/issues/1109)) ([2b99792](https://github.com/bioconda/bioconda-utils/commit/2b997926464528ba965f8cdf75a4b1d74e84d8d0))

## [4.4.1](https://github.com/bioconda/bioconda-utils/compare/v4.4.0...v4.4.1) (2026-05-06)


### Bug Fixes

* remove reference to non-existent file ([#1106](https://github.com/bioconda/bioconda-utils/issues/1106)) ([7a6adce](https://github.com/bioconda/bioconda-utils/commit/7a6adceec9e2f922c71d506f95ec3a4385c7f961))

## [4.4.0](https://github.com/bioconda/bioconda-utils/compare/v4.3.2...v4.4.0) (2026-04-28)


### Features

* add support for local (file://) channels ([#1103](https://github.com/bioconda/bioconda-utils/issues/1103)) ([0777f5e](https://github.com/bioconda/bioconda-utils/commit/0777f5ecea969bf52e09eb381437667fa1cfd067))

## [4.3.2](https://github.com/bioconda/bioconda-utils/compare/v4.3.1...v4.3.2) (2026-04-19)


### Bug Fixes

* force finalized render on linux-64 / compiled recipes; drop no-op __glibc monkeypatch ([#1095](https://github.com/bioconda/bioconda-utils/issues/1095)) ([#1100](https://github.com/bioconda/bioconda-utils/issues/1100)) ([be77f11](https://github.com/bioconda/bioconda-utils/commit/be77f11587e35d4fcb38af740dbee9ccb85ea017))

## [4.3.1](https://github.com/bioconda/bioconda-utils/compare/v4.3.0...v4.3.1) (2026-04-09)


### Bug Fixes

* **utils:** patch conda-build to include __glibc in hashes when using stdlib('c') ([#1096](https://github.com/bioconda/bioconda-utils/issues/1096)) ([027cbc8](https://github.com/bioconda/bioconda-utils/commit/027cbc85d1f9aa15f932901e58ab18f4cfb75ae3))

## [4.3.0](https://github.com/bioconda/bioconda-utils/compare/v4.2.0...v4.3.0) (2026-04-08)


### Features

* allow and require {{ stdlib("c") }} in recipes ([#1091](https://github.com/bioconda/bioconda-utils/issues/1091)) ([7969780](https://github.com/bioconda/bioconda-utils/commit/7969780d1ef45491e0d3a96e10db6669c4b13c84))
* bump deps 4-7-2026 ([#1094](https://github.com/bioconda/bioconda-utils/issues/1094)) ([3dcb072](https://github.com/bioconda/bioconda-utils/commit/3dcb07274a94b10bc8741b2acda98ef5f45077ca))

## [4.2.0](https://github.com/bioconda/bioconda-utils/compare/v4.1.0...v4.2.0) (2026-04-02)


### Features

* Bump deps 4-2-2026 ([#1087](https://github.com/bioconda/bioconda-utils/issues/1087)) ([9e5e044](https://github.com/bioconda/bioconda-utils/commit/9e5e0441799d2c52f5459751f1ebea8c2a3cfa13))

## [4.1.0](https://github.com/bioconda/bioconda-utils/compare/v4.0.0...v4.1.0) (2026-03-04)


### Features

* eliminate redundant host-side solver run for Docker builds ([#1081](https://github.com/bioconda/bioconda-utils/issues/1081)) ([3d4c9e1](https://github.com/bioconda/bioconda-utils/commit/3d4c9e1110ce0f9d7915685f1a43752bdda3e085))
* pre-solved environments for mulled tests ([#1082](https://github.com/bioconda/bioconda-utils/issues/1082)) ([af1ac9c](https://github.com/bioconda/bioconda-utils/commit/af1ac9c8ddfa17f4055aab065aa61b93973f8c30))


### Bug Fixes

* add raise_for_status to CircleCI workflow API call ([#1083](https://github.com/bioconda/bioconda-utils/issues/1083)) ([2f558ee](https://github.com/bioconda/bioconda-utils/commit/2f558ee0664af9fbd4a2435ca8d7001c6c28cb19))

## [4.0.0](https://github.com/bioconda/bioconda-utils/compare/v3.9.2...v4.0.0) (2026-02-11)


### ⚠ BREAKING CHANGES

* also find tests under outputs, ensure all outputs have tests, ensure outputs names are different from package name ([#1057](https://github.com/bioconda/bioconda-utils/issues/1057))

### Bug Fixes

* also find tests under outputs, ensure all outputs have tests, ensure outputs names are different from package name ([#1057](https://github.com/bioconda/bioconda-utils/issues/1057)) ([dd17aa7](https://github.com/bioconda/bioconda-utils/commit/dd17aa76b2410901649fb33c14e876452d26be1b))
* update actions ([#1076](https://github.com/bioconda/bioconda-utils/issues/1076)) ([e301b5c](https://github.com/bioconda/bioconda-utils/commit/e301b5c6d8139ce80fddb7262c9355cf3284320b))
* Update anaconda-client version to 1.14.* ([#1075](https://github.com/bioconda/bioconda-utils/issues/1075)) ([0bdd2a9](https://github.com/bioconda/bioconda-utils/commit/0bdd2a9202ec84e00c0ec923a24fafe68e9ee3a0)), closes [#1074](https://github.com/bioconda/bioconda-utils/issues/1074)

## [3.9.2](https://github.com/bioconda/bioconda-utils/compare/v3.9.1...v3.9.2) (2026-01-09)


### Bug Fixes

* remove deprecated pkg_resources usage ahead of planned removal in Setuptools ≥81 ([#1058](https://github.com/bioconda/bioconda-utils/issues/1058)) ([0ef2df1](https://github.com/bioconda/bioconda-utils/commit/0ef2df1a5395e0111446fe79b9e1efdd5d67a7af))
* unexpected arg 'label' ([#1065](https://github.com/bioconda/bioconda-utils/issues/1065)) ([16f2ab9](https://github.com/bioconda/bioconda-utils/commit/16f2ab9b48b8337647e4e4acfc6263c0592dd4b4))

## [3.9.1](https://github.com/bioconda/bioconda-utils/compare/v3.9.0...v3.9.1) (2025-08-13)


### Bug Fixes

* wrong jinja function definitions ([#1063](https://github.com/bioconda/bioconda-utils/issues/1063)) ([b94aa79](https://github.com/bioconda/bioconda-utils/commit/b94aa7938b3088babe7309d6ec2b8a6e0157331d))

## [3.9.0](https://github.com/bioconda/bioconda-utils/compare/v3.8.0...v3.9.0) (2025-08-12)


### Features

* Bump deps 8-10-2025 ([#1059](https://github.com/bioconda/bioconda-utils/issues/1059)) ([7a8754f](https://github.com/bioconda/bioconda-utils/commit/7a8754fc178488cf5d04b40a943dd92d71f0dd33))

## [3.8.0](https://github.com/bioconda/bioconda-utils/compare/v3.7.2...v3.8.0) (2025-08-01)


### Features

* replace deprecated find_packages with find_namespace_packages ([#1055](https://github.com/bioconda/bioconda-utils/issues/1055)) ([2ba618a](https://github.com/bioconda/bioconda-utils/commit/2ba618a41b8f2f6597c4802a49aa8c3999239fb0))
* Update dependencies to latest versions ([#1054](https://github.com/bioconda/bioconda-utils/issues/1054)) ([c6698e3](https://github.com/bioconda/bioconda-utils/commit/c6698e3b31439cea12fd477bbf800d62f0c48501))


### Bug Fixes

* handle recipes with an empty extra section ([#1050](https://github.com/bioconda/bioconda-utils/issues/1050)) ([d6b01ec](https://github.com/bioconda/bioconda-utils/commit/d6b01ecdbdea32a6e3f21d5127500ad72d4797ab))
* keep existing patches during bioconductor updates ([#1041](https://github.com/bioconda/bioconda-utils/issues/1041)) ([2d97074](https://github.com/bioconda/bioconda-utils/commit/2d97074e08e63504bfa88e2a79fa77c34aeb22bb))

### [3.7.2](https://www.github.com/bioconda/bioconda-utils/compare/v3.7.1...v3.7.2) (2025-03-20)


### Bug Fixes

* include pypi.org/packages in PyPi hoster_pattern ([#1038](https://www.github.com/bioconda/bioconda-utils/issues/1038)) ([155fc91](https://www.github.com/bioconda/bioconda-utils/commit/155fc919464d8fad43d9eeba5481f75738b9bfa6))
* networkx NodeView and random.shuffle incompatible ([#1035](https://www.github.com/bioconda/bioconda-utils/issues/1035)) ([0127c7f](https://www.github.com/bioconda/bioconda-utils/commit/0127c7f1605394731d98a177e439370add40de75))

### [3.7.1](https://www.github.com/bioconda/bioconda-utils/compare/v3.7.0...v3.7.1) (2025-01-28)


### Bug Fixes

* allow tilde in conda version constraints ([#1033](https://www.github.com/bioconda/bioconda-utils/issues/1033)) ([017e54d](https://www.github.com/bioconda/bioconda-utils/commit/017e54de1779e4e0284fa02ca379c585d416c30c))

## [3.7.0](https://www.github.com/bioconda/bioconda-utils/compare/v3.6.1...v3.7.0) (2025-01-06)


### Features

* add liblzma-devel to host deps for compiled bioc pkgs ([#1029](https://www.github.com/bioconda/bioconda-utils/issues/1029)) ([7194737](https://www.github.com/bioconda/bioconda-utils/commit/7194737f1b9cc3f605318a1e706f8c6810f74e59))
* Bioconductor skeleton updates ([#1027](https://www.github.com/bioconda/bioconda-utils/issues/1027)) ([5a14a3e](https://www.github.com/bioconda/bioconda-utils/commit/5a14a3ef9277687e270a682911bded08868ee362))
* improve build failure table in wiki ([#1031](https://www.github.com/bioconda/bioconda-utils/issues/1031)) ([f25bff9](https://www.github.com/bioconda/bioconda-utils/commit/f25bff924f7dac7b5ed8293dc5d1e54fb1f8f074))


### Bug Fixes

* don't decode ([#1030](https://www.github.com/bioconda/bioconda-utils/issues/1030)) ([0a4d558](https://www.github.com/bioconda/bioconda-utils/commit/0a4d5583f86f0752712158a77ca43049ce29ea74))

### [3.6.1](https://www.github.com/bioconda/bioconda-utils/compare/v3.6.0...v3.6.1) (2024-12-14)


### Bug Fixes

* prune stopped containers after build ([#1025](https://www.github.com/bioconda/bioconda-utils/issues/1025)) ([3a178ef](https://www.github.com/bioconda/bioconda-utils/commit/3a178ef60899c73be1e7993d0c02229da9e19570))

## [3.6.0](https://www.github.com/bioconda/bioconda-utils/compare/v3.5.0...v3.6.0) (2024-12-13)


### Features

* report resource usage before and after builds ([#1023](https://www.github.com/bioconda/bioconda-utils/issues/1023)) ([08ea458](https://www.github.com/bioconda/bioconda-utils/commit/08ea458d205232c57da4b4c4eaeb014d8cb69614))

## [3.5.0](https://www.github.com/bioconda/bioconda-utils/compare/v3.4.1...v3.5.0) (2024-11-29)


### Features

* add rust to should_use_compilers lint ([#1018](https://www.github.com/bioconda/bioconda-utils/issues/1018)) ([0dacce9](https://www.github.com/bioconda/bioconda-utils/commit/0dacce91865e649061b7d18008c34789287c65fa))


### Bug Fixes

* success check does not consider pkg_dir [#836](https://www.github.com/bioconda/bioconda-utils/issues/836) ([#838](https://www.github.com/bioconda/bioconda-utils/issues/838)) ([6240d31](https://www.github.com/bioconda/bioconda-utils/commit/6240d31e706b91b4b217ab10305fb84aabd8a147))

### [3.4.1](https://www.github.com/bioconda/bioconda-utils/compare/v3.4.0...v3.4.1) (2024-10-28)


### Bug Fixes

* fix image artifact regex to match GitHub Actions filename ([#1013](https://www.github.com/bioconda/bioconda-utils/issues/1013)) ([c1adeea](https://www.github.com/bioconda/bioconda-utils/commit/c1adeeac7125a1483cd3ab57c2dd034a0f6978e3))

## [3.4.0](https://www.github.com/bioconda/bioconda-utils/compare/v3.3.2...v3.4.0) (2024-10-21)


### Features

* Update dependencies to latest versions - less complex ([#1011](https://www.github.com/bioconda/bioconda-utils/issues/1011)) ([167f348](https://www.github.com/bioconda/bioconda-utils/commit/167f348724e77384859e54c23b5226f2e67a1975))

### [3.3.2](https://www.github.com/bioconda/bioconda-utils/compare/v3.3.1...v3.3.2) (2024-08-28)


### Bug Fixes

* token for CircleCI artifacts ([#1001](https://www.github.com/bioconda/bioconda-utils/issues/1001)) ([a5882cc](https://www.github.com/bioconda/bioconda-utils/commit/a5882cc87c0e451483d19f8bba701496cc058883))

### [3.3.1](https://www.github.com/bioconda/bioconda-utils/compare/v3.3.0...v3.3.1) (2024-06-06)


### Bug Fixes

* add missing Arm platforms to skip existing builds ([#999](https://www.github.com/bioconda/bioconda-utils/issues/999)) ([bbc8758](https://www.github.com/bioconda/bioconda-utils/commit/bbc87583db660ccabdbd0d6fc4e14a8e9721551d))

## [3.3.0](https://www.github.com/bioconda/bioconda-utils/compare/v3.2.0...v3.3.0) (2024-06-03)


### Features

* Update pinning 2024-05 ([#991](https://www.github.com/bioconda/bioconda-utils/issues/991)) ([d48d6e4](https://www.github.com/bioconda/bioconda-utils/commit/d48d6e4f09046bf4142a63805e1366f655cefd71))

## [3.2.0](https://www.github.com/bioconda/bioconda-utils/compare/v3.1.0...v3.2.0) (2024-06-02)


### Features

* Update base-glibc-*-bash images to 3.1 ([#996](https://www.github.com/bioconda/bioconda-utils/issues/996)) ([e7c6ca0](https://www.github.com/bioconda/bioconda-utils/commit/e7c6ca0bf7bf2a0815c694634e45d7dff0aa483a))


### Bug Fixes

* Pass pkg_format to container-based build ([#994](https://www.github.com/bioconda/bioconda-utils/issues/994)) ([e3f23ed](https://www.github.com/bioconda/bioconda-utils/commit/e3f23ed70300d97a8f99c5bace7dbba0f559bd19))

## [3.1.0](https://www.github.com/bioconda/bioconda-utils/compare/v3.0.0...v3.1.0) (2024-06-01)


### Features

* Update dependencies to latest versions ([#992](https://www.github.com/bioconda/bioconda-utils/issues/992)) ([8c0fe35](https://www.github.com/bioconda/bioconda-utils/commit/8c0fe3548e8087a82050d8cefcfe01e909e61c01))

## [3.0.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.15.1...v3.0.0) (2024-05-17)


### ⚠ BREAKING CHANGES

* Separate docs-only requirements (#986)
* Remove defaults channel dependency (#985)

### Miscellaneous Chores

* Remove defaults channel dependency ([#985](https://www.github.com/bioconda/bioconda-utils/issues/985)) ([eb043dc](https://www.github.com/bioconda/bioconda-utils/commit/eb043dc2649bcdf63c11f19993660b58ec215cb7))
* Separate docs-only requirements ([#986](https://www.github.com/bioconda/bioconda-utils/issues/986)) ([09d108e](https://www.github.com/bioconda/bioconda-utils/commit/09d108e796cb4fce317c475b7d26bbaea124619c))

### [2.15.1](https://www.github.com/bioconda/bioconda-utils/compare/v2.15.0...v2.15.1) (2024-05-08)


### Bug Fixes

* test_package for .tar.bz2 and .conda ([#983](https://www.github.com/bioconda/bioconda-utils/issues/983)) ([c683290](https://www.github.com/bioconda/bioconda-utils/commit/c683290319d4f148644972b6caf626be6d1c6c99))

## [2.15.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.14.0...v2.15.0) (2024-05-03)


### Features

* Add support for .conda format ([#981](https://www.github.com/bioconda/bioconda-utils/issues/981)) ([125c9ea](https://www.github.com/bioconda/bioconda-utils/commit/125c9ea5e362b7e5e63dfcbfae995fa3eeb58ce8))
* choose worker recipes by depth level ([#950](https://www.github.com/bioconda/bioconda-utils/issues/950)) ([4c51ae3](https://www.github.com/bioconda/bioconda-utils/commit/4c51ae31158b0154cf3ed381c4a3ad8b9bff7f14))
* Update dependencies to latest versions ([#972](https://www.github.com/bioconda/bioconda-utils/issues/972)) ([dc6ca07](https://www.github.com/bioconda/bioconda-utils/commit/dc6ca07a977dfbf7cbc2d25f884dc0333d611116))
* Use conda/conda-build instead of mamba/conda-mambabuild ([#980](https://www.github.com/bioconda/bioconda-utils/issues/980)) ([17cbc7f](https://www.github.com/bioconda/bioconda-utils/commit/17cbc7fb411864c7c22ff33b40682c0f43e016cc))


### Bug Fixes

* handle PR list with no items ([#975](https://www.github.com/bioconda/bioconda-utils/issues/975)) ([869577a](https://www.github.com/bioconda/bioconda-utils/commit/869577a76933c2d7bcf386c1179ef454bdc18543))
* Ignore src_cache for container-built packages ([125c9ea](https://www.github.com/bioconda/bioconda-utils/commit/125c9ea5e362b7e5e63dfcbfae995fa3eeb58ce8))
* Ignore Zstandard-packed repodata artifact ([125c9ea](https://www.github.com/bioconda/bioconda-utils/commit/125c9ea5e362b7e5e63dfcbfae995fa3eeb58ce8))
* use circleci api v1.1 to avoid login error ([#982](https://www.github.com/bioconda/bioconda-utils/issues/982)) ([ebafe92](https://www.github.com/bioconda/bioconda-utils/commit/ebafe92ae01dc4a573e861764a4e837bd1321af3))

## [2.14.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.13.2...v2.14.0) (2024-04-01)


### Features

* fetch artifacts from GitHub Actions ([#973](https://www.github.com/bioconda/bioconda-utils/issues/973)) ([858e1cf](https://www.github.com/bioconda/bioconda-utils/commit/858e1cfdd4435aca16c9978df5463db845ff9fe3))
* update deployment target for osx-arm64 ([#967](https://www.github.com/bioconda/bioconda-utils/issues/967)) ([a7c591e](https://www.github.com/bioconda/bioconda-utils/commit/a7c591ea51fdf3308a0075951e8f5efee783c8d1))

### [2.13.2](https://www.github.com/bioconda/bioconda-utils/compare/v2.13.1...v2.13.2) (2024-03-27)


### Bug Fixes

* update anaconda-client=1.12 to fix uploads ([#970](https://www.github.com/bioconda/bioconda-utils/issues/970)) ([06dcacc](https://www.github.com/bioconda/bioconda-utils/commit/06dcacca60c17c1a97770e14ae6348ac7acbe9a6))

### [2.13.1](https://www.github.com/bioconda/bioconda-utils/compare/v2.13.0...v2.13.1) (2024-03-27)


### Bug Fixes

* detect errors when uploading artifacts ([#968](https://www.github.com/bioconda/bioconda-utils/issues/968)) ([d0a79cd](https://www.github.com/bioconda/bioconda-utils/commit/d0a79cdd5aeed30c4da88e2135329d66b336832f))

## [2.13.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.12.0...v2.13.0) (2024-03-22)


### Features

* add osx-arm64 to platform checks ([#965](https://www.github.com/bioconda/bioconda-utils/issues/965)) ([9f6df10](https://www.github.com/bioconda/bioconda-utils/commit/9f6df10bfecd048956acc80e7bb3d57952585529))

## [2.12.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.11.1...v2.12.0) (2024-03-18)


### Features

* add support for excluding otherwise-selected recipes ([#962](https://www.github.com/bioconda/bioconda-utils/issues/962)) ([3946732](https://www.github.com/bioconda/bioconda-utils/commit/3946732eb6129f6905e53b62d76287e09d4bef36))
* bioconductor improvements ([#944](https://www.github.com/bioconda/bioconda-utils/issues/944)) ([b007d34](https://www.github.com/bioconda/bioconda-utils/commit/b007d34e6c723f7f9d6fcb5a6f58e072d4618cdf))
* Bulk build failure wiki ([#948](https://www.github.com/bioconda/bioconda-utils/issues/948)) ([18f988d](https://www.github.com/bioconda/bioconda-utils/commit/18f988d70966f6f6296170d96cc1ced51ad10392))


### Bug Fixes

* Do not emit cython_needs_compiler if compiler("cxx") is set ([#927](https://www.github.com/bioconda/bioconda-utils/issues/927)) ([8255afd](https://www.github.com/bioconda/bioconda-utils/commit/8255afdd9e5c0fd3cb09cb11269f5ff3397c959e))

### [2.11.1](https://www.github.com/bioconda/bioconda-utils/compare/v2.11.0...v2.11.1) (2023-12-13)


### Bug Fixes

* add local channel for docker builds ([#945](https://www.github.com/bioconda/bioconda-utils/issues/945)) ([de8ce00](https://www.github.com/bioconda/bioconda-utils/commit/de8ce00d1ccf6a395ff6adce97f71b5c6059500f))
* Fix version number check in repodata_patches_no_version_bump() ([#946](https://www.github.com/bioconda/bioconda-utils/issues/946)) ([73e69b2](https://www.github.com/bioconda/bioconda-utils/commit/73e69b2f9aabb06f693518b8ee195c7fa897bc76))

## [2.11.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.10.0...v2.11.0) (2023-11-30)


### Features

* make GITHUB_TOKEN optional for fetch ([#942](https://www.github.com/bioconda/bioconda-utils/issues/942)) ([c0eab1d](https://www.github.com/bioconda/bioconda-utils/commit/c0eab1d7224d6b13ebe399e7933460249e4e9a58))

## [2.10.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.9.0...v2.10.0) (2023-11-26)


### Features

* live logs for mulled build ([#939](https://www.github.com/bioconda/bioconda-utils/issues/939)) ([7f83d7f](https://www.github.com/bioconda/bioconda-utils/commit/7f83d7f66ab81279a5d7c990b9311d493d416d5b))


### Bug Fixes

* specify involucro path when uploading ([#941](https://www.github.com/bioconda/bioconda-utils/issues/941)) ([3086cc0](https://www.github.com/bioconda/bioconda-utils/commit/3086cc083213b9084ba7d0ee5bc12e0d86cebc0b))


### Documentation

* run_export -> run_exports plural in help message ([#928](https://www.github.com/bioconda/bioconda-utils/issues/928)) ([2c5d4ad](https://www.github.com/bioconda/bioconda-utils/commit/2c5d4ad754f7bfa17b90495dc602118c7270d4bc))

## [2.9.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.8.0...v2.9.0) (2023-11-05)


### Features

* use new container version by default (3.0) ([#935](https://www.github.com/bioconda/bioconda-utils/issues/935)) ([11d53db](https://www.github.com/bioconda/bioconda-utils/commit/11d53dbb18d5edf0a6a546c5a53c6d5e942dfc4a))

## [2.8.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.7.0...v2.8.0) (2023-11-02)


### Features

* Enable Live logs and add option to disable ([#930](https://www.github.com/bioconda/bioconda-utils/issues/930)) ([47eaadc](https://www.github.com/bioconda/bioconda-utils/commit/47eaadcd4f0da856733e3fd3170d3451ec9c4b8d))


### Bug Fixes

* try locale C.utf8 ([#931](https://www.github.com/bioconda/bioconda-utils/issues/931)) ([584fcdd](https://www.github.com/bioconda/bioconda-utils/commit/584fcddd45854b88cdf4af72df0a1ad5cc3c9fcc))

## [2.7.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.6.0...v2.7.0) (2023-10-14)


### Features

* add support to run build for recipes with linux-aarch64 additional-platforms ([#923](https://www.github.com/bioconda/bioconda-utils/issues/923)) ([55671f7](https://www.github.com/bioconda/bioconda-utils/commit/55671f77124065fd09bb7d9c4a856cf0e87e48a4))

## [2.6.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.5.0...v2.6.0) (2023-10-08)


### Features

* download aarch64 artifacts from CircleCI ([#921](https://www.github.com/bioconda/bioconda-utils/issues/921)) ([b9cddd4](https://www.github.com/bioconda/bioconda-utils/commit/b9cddd42eb7c45dbbd207cf5d209ea328c02eff1))

## [2.5.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.4.0...v2.5.0) (2023-10-04)


### Features

* add special lints for bioconda-repodata-patches recipe ([#855](https://www.github.com/bioconda/bioconda-utils/issues/855)) ([11c9229](https://www.github.com/bioconda/bioconda-utils/commit/11c92296bbc566fcd481ea45c4d55247b4ba154d))


### Bug Fixes

* adding "vals" to GithubRelease changes for API and expanded assets ([#912](https://www.github.com/bioconda/bioconda-utils/issues/912)) ([9e0e445](https://www.github.com/bioconda/bioconda-utils/commit/9e0e44581cade8d994a5b923964df060122b7519))
* Remove htslib build pinning ([#917](https://www.github.com/bioconda/bioconda-utils/issues/917)) ([c7efb92](https://www.github.com/bioconda/bioconda-utils/commit/c7efb9250312abdcfbdc10be60b5a0fa92e52726))
* Version constraints can start with `!` as well ([#919](https://www.github.com/bioconda/bioconda-utils/issues/919)) ([ee56f6e](https://www.github.com/bioconda/bioconda-utils/commit/ee56f6e1d20aa7c96f150ff79a084faf0521e70b)), closes [#918](https://www.github.com/bioconda/bioconda-utils/issues/918)


### Documentation

* try to clarify some confusion with run_exports. ([#914](https://www.github.com/bioconda/bioconda-utils/issues/914)) ([417e7da](https://www.github.com/bioconda/bioconda-utils/commit/417e7da6524c71ac0aafdcd75244bd001de17efd))

## [2.4.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.3.4...v2.4.0) (2023-08-24)


### Features

* lint missing run exports ([#908](https://www.github.com/bioconda/bioconda-utils/issues/908)) ([84f5c0c](https://www.github.com/bioconda/bioconda-utils/commit/84f5c0c0b4ec4ba4f1756cbe74da50151efa77a3))


### Bug Fixes

* recover --docker-base-image feature ([#906](https://www.github.com/bioconda/bioconda-utils/issues/906)) ([aa08857](https://www.github.com/bioconda/bioconda-utils/commit/aa088572d3721837d08556634961c5c7d86814c1))
* swaps from github API to expanding the assets ([#907](https://www.github.com/bioconda/bioconda-utils/issues/907)) ([2099a40](https://www.github.com/bioconda/bioconda-utils/commit/2099a405f1b888699eb2026146aa0b4f3f070fb0))
* use package name instead of folder for build failure list dag check ([#910](https://www.github.com/bioconda/bioconda-utils/issues/910)) ([11fb14f](https://www.github.com/bioconda/bioconda-utils/commit/11fb14fd1a95c05dca96887d0d9935f6954447e2))

### [2.3.4](https://www.github.com/bioconda/bioconda-utils/compare/v2.3.3...v2.3.4) (2023-07-15)


### Bug Fixes

* update pinning for libxml2 due to conda-forge migration ([#903](https://www.github.com/bioconda/bioconda-utils/issues/903)) ([ee226f8](https://www.github.com/bioconda/bioconda-utils/commit/ee226f8e84a0820430c105412f08714a4de34715))

### [2.3.3](https://www.github.com/bioconda/bioconda-utils/compare/v2.3.2...v2.3.3) (2023-07-06)


### Bug Fixes

* adds alternate lookup if base lookup fails ([#896](https://www.github.com/bioconda/bioconda-utils/issues/896)) ([17a1475](https://www.github.com/bioconda/bioconda-utils/commit/17a147508a64bdafb6031c05a75724b25669ec8d))
* update r-base pinning ([#901](https://www.github.com/bioconda/bioconda-utils/issues/901)) ([54d8702](https://www.github.com/bioconda/bioconda-utils/commit/54d870205d823b6f292df5258b980cbbaa97df77))

### [2.3.2](https://www.github.com/bioconda/bioconda-utils/compare/v2.3.1...v2.3.2) (2023-06-29)


### Bug Fixes

* update to boa 0.15 which supports strict channel priorities ([#887](https://www.github.com/bioconda/bioconda-utils/issues/887)) ([52f5e6d](https://www.github.com/bioconda/bioconda-utils/commit/52f5e6db3262dd36ac88c4db72dbf7085712eb46))

### [2.3.1](https://www.github.com/bioconda/bioconda-utils/compare/v2.3.0...v2.3.1) (2023-06-07)


### Bug Fixes

* improved release workflow ([7abe60d](https://www.github.com/bioconda/bioconda-utils/commit/7abe60dec3e457fa98cff6dd0428327564f4315e))
* improved release workflow ([18aa50b](https://www.github.com/bioconda/bioconda-utils/commit/18aa50bbcf8d11e4229c0b1a0e1b8beaac58eab7))
* improved release workflow ([62b8ebe](https://www.github.com/bioconda/bioconda-utils/commit/62b8ebee298a6aaec5cc5fc75af7a9aeec2afde5))

## [2.3.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.2.1...v2.3.0) (2023-06-07)


### Features

* always add a fallback archive URL to the meta.yaml when using bioconductor-skeleton ([#886](https://www.github.com/bioconda/bioconda-utils/issues/886)) ([d885495](https://www.github.com/bioconda/bioconda-utils/commit/d885495d54b177411863fdca3bdfa35ca781457f))


### Bug Fixes

* various little fixes for build failure records and automatic skiplisting ([#894](https://www.github.com/bioconda/bioconda-utils/issues/894)) ([715efc2](https://www.github.com/bioconda/bioconda-utils/commit/715efc27319afda8b7fe19a0d112a84e8b8569c9))

### [2.2.1](https://www.github.com/bioconda/bioconda-utils/compare/v2.2.0...v2.2.1) (2023-05-22)


### Bug Fixes

* use git cli to obtain recipe commit sha, since there seems to be no fast and correct way to do that with gitpython ([#892](https://www.github.com/bioconda/bioconda-utils/issues/892)) ([a6fd713](https://www.github.com/bioconda/bioconda-utils/commit/a6fd7134d03fe39760654d63a9c279c0bd92afd5))

## [2.2.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.1.0...v2.2.0) (2023-05-22)


### Features

* add subcommand to skiplist a given recipe using the new recipe specific mechanism; in addition, some fixes for the new skiplisting approach, and renaming blacklist into skiplist ([#890](https://www.github.com/bioconda/bioconda-utils/issues/890)) ([da7a912](https://www.github.com/bioconda/bioconda-utils/commit/da7a912c72a3b2d5566804b942ffecd585edd803))

## [2.1.0](https://www.github.com/bioconda/bioconda-utils/compare/v2.0.0...v2.1.0) (2023-05-21)


### Features

* add ability to store build failures as yaml next to recipe, add flag to automatically do so upon build failures, consider such files as blacklisting if they include `blacklist: true`. ([#888](https://www.github.com/bioconda/bioconda-utils/issues/888)) ([e78c120](https://www.github.com/bioconda/bioconda-utils/commit/e78c120a239cf1b845aba44043d51b89f7a27d55))

## [2.0.0](https://www.github.com/bioconda/bioconda-utils/compare/v1.7.1...v2.0.0) (2023-05-18)


### ⚠ BREAKING CHANGES

* remove old unused bot code and simplejson dependency (#883)

### Features

* remove old unused bot code and simplejson dependency ([#883](https://www.github.com/bioconda/bioconda-utils/issues/883)) ([cab3df5](https://www.github.com/bioconda/bioconda-utils/commit/cab3df5de9ba50a181b4f64954dd513c828957d0))

### [1.7.1](https://www.github.com/bioconda/bioconda-utils/compare/v1.7.0...v1.7.1) (2023-05-11)


### Bug Fixes

* support proxy settings via the usual environment variables (HTTPS_PROXY, ...) ([#881](https://www.github.com/bioconda/bioconda-utils/issues/881)) ([5d21b64](https://www.github.com/bioconda/bioconda-utils/commit/5d21b64aced5f8406dfd1de72d58e4c11b98d54f))

## [1.7.0](https://www.github.com/bioconda/bioconda-utils/compare/v1.6.2...v1.7.0) (2023-05-08)


### Performance Improvements

* update to latest conda-forge pinnings and ditch building for Python 3.7 and 3.6 ([#878](https://www.github.com/bioconda/bioconda-utils/issues/878)) ([0704708](https://www.github.com/bioconda/bioconda-utils/commit/0704708238a0793b0f9d7363dc2470418952030d))
* update to latest conda-forge pinnings and ditch building for Python 3.7 and 3.6 ([#878](https://www.github.com/bioconda/bioconda-utils/issues/878)) ([6b5e9f5](https://www.github.com/bioconda/bioconda-utils/commit/6b5e9f53bce9380ff9495dedd2abe45fb9dfcf07))


### Miscellaneous Chores

* release 1.7.0 ([9bf3ba9](https://www.github.com/bioconda/bioconda-utils/commit/9bf3ba91c2a00d890b52121203cc8a2e296fdfaf))

### [1.6.2](https://www.github.com/bioconda/bioconda-utils/compare/v1.6.1...v1.6.2) (2023-05-04)


### Bug Fixes

* fix obtaining LegacyVersion class from pkg_resources ([bceae0f](https://www.github.com/bioconda/bioconda-utils/commit/bceae0f87c5a9008e8a6dd9e9d98a3a1f8313f51))

### [1.6.1](https://www.github.com/bioconda/bioconda-utils/compare/v1.6.0...v1.6.1) (2023-05-04)


### Bug Fixes

* use strict channel priorities in the right order in the container image ([#874](https://www.github.com/bioconda/bioconda-utils/issues/874)) ([6e6c91a](https://www.github.com/bioconda/bioconda-utils/commit/6e6c91a5af5d857f157eb5250f2f87ad56fbc28d))

## [1.6.0](https://www.github.com/bioconda/bioconda-utils/compare/v1.5.7...v1.6.0) (2023-05-02)


### Features

* Add --mulled-conda-image ([#867](https://www.github.com/bioconda/bioconda-utils/issues/867)) ([1923d24](https://www.github.com/bioconda/bioconda-utils/commit/1923d24c4f3cd38740ecfbf240b92d5eb1432e09))
* add Linux aarch64/arm64 support for bioconda-utils ([#866](https://www.github.com/bioconda/bioconda-utils/issues/866)) ([794ec06](https://www.github.com/bioconda/bioconda-utils/commit/794ec068afd3b1eaababb79e2680cf2ad3fdc1a2))


### Bug Fixes

* allow lint for blacklist to see blacklisted recipes ([#863](https://www.github.com/bioconda/bioconda-utils/issues/863)) ([0e63e73](https://www.github.com/bioconda/bioconda-utils/commit/0e63e73c22e3c1160eb5c8ad3f35c34ac4ea6f27))
* fix autobump ([#865](https://www.github.com/bioconda/bioconda-utils/issues/865)) ([b6b674c](https://www.github.com/bioconda/bioconda-utils/commit/b6b674ca81326a6bd6700cb9802b3d7440c08762))


### Performance Improvements

* upgrade to latest conda, conda-build, and boa versions ([#872](https://www.github.com/bioconda/bioconda-utils/issues/872)) ([21a6452](https://www.github.com/bioconda/bioconda-utils/commit/21a6452fcad99b78f976746a2b14339e094327df))

### [1.5.7](https://www.github.com/bioconda/bioconda-utils/compare/v1.5.6...v1.5.7) (2023-03-24)


### Bug Fixes

* uploading of noarch artifacts and other small improvements to artifact uploading ([#860](https://www.github.com/bioconda/bioconda-utils/issues/860)) ([da41c36](https://www.github.com/bioconda/bioconda-utils/commit/da41c365350aaacca0b779ef62068515f1c3c19e))

### [1.5.6](https://www.github.com/bioconda/bioconda-utils/compare/v1.5.5...v1.5.6) (2023-03-23)


### Bug Fixes

* properly handle platforms as list ([0b2cf30](https://www.github.com/bioconda/bioconda-utils/commit/0b2cf301d5a6344541c43e9e333105c5d7c55c12))

### [1.5.5](https://www.github.com/bioconda/bioconda-utils/compare/v1.5.4...v1.5.5) (2023-03-23)


### Bug Fixes

* improved logging for artifact upload, use QUAY_LOGIN env var ([6b7a56d](https://www.github.com/bioconda/bioconda-utils/commit/6b7a56d5fb861dc81c1b48fdc5343d97d50d0725))

### [1.5.4](https://www.github.com/bioconda/bioconda-utils/compare/v1.5.3...v1.5.4) (2023-03-10)


### Bug Fixes

* use correct ssl certs for skopeo upload ([#856](https://www.github.com/bioconda/bioconda-utils/issues/856)) ([a48dcf3](https://www.github.com/bioconda/bioconda-utils/commit/a48dcf3ef5b72829ea2787847e1ec4d24ba04893))

### [1.5.3](https://www.github.com/bioconda/bioconda-utils/compare/v1.5.2...v1.5.3) (2023-03-09)


### Bug Fixes

* load config before instantiating repodata in artifact upload ([#853](https://www.github.com/bioconda/bioconda-utils/issues/853)) ([946442f](https://www.github.com/bioconda/bioconda-utils/commit/946442fd6386f5e8fd61df125c7bbc8d95837e9a))

### [1.5.2](https://www.github.com/bioconda/bioconda-utils/compare/v1.5.1...v1.5.2) (2023-03-09)


### Bug Fixes

* platform specific artifact upload and fixed file renaming for container image upload ([#851](https://www.github.com/bioconda/bioconda-utils/issues/851)) ([b56e1a4](https://www.github.com/bioconda/bioconda-utils/commit/b56e1a44ab8b10721fd5c530aaa7a8e8b56a8e21))

### [1.5.1](https://www.github.com/bioconda/bioconda-utils/compare/v1.5.0...v1.5.1) (2023-03-08)


### Bug Fixes

* fix skopeo based upload of container images from build artifacts by removing colons in filenames ([#849](https://www.github.com/bioconda/bioconda-utils/issues/849)) ([4f2eec5](https://www.github.com/bioconda/bioconda-utils/commit/4f2eec5fbc3a44738b25ae601684a29646feacf9))

## [1.5.0](https://www.github.com/bioconda/bioconda-utils/compare/v1.4.0...v1.5.0) (2023-03-02)


### Features

* make use of BIOCONDA_LABEL if specified when calling handle-merged-pr ([#845](https://www.github.com/bioconda/bioconda-utils/issues/845)) ([bc30cb5](https://www.github.com/bioconda/bioconda-utils/commit/bc30cb582cd6aad5062eae770697a32ea4706d81))

## [1.4.0](https://www.github.com/bioconda/bioconda-utils/compare/v1.3.1...v1.4.0) (2023-03-02)


### Features

* bot-free merge handling ([#841](https://www.github.com/bioconda/bioconda-utils/issues/841)) ([1122dd3](https://www.github.com/bioconda/bioconda-utils/commit/1122dd34b5169c6a61d9da00c1af63a5976f2cf0))

### [1.3.1](https://www.github.com/bioconda/bioconda-utils/compare/v1.3.0...v1.3.1) (2023-03-01)


### Bug Fixes

* Change logic for checking if there are missing commits in a branch vs… ([#843](https://www.github.com/bioconda/bioconda-utils/issues/843)) ([836ecee](https://www.github.com/bioconda/bioconda-utils/commit/836ecee662aaf7fd0e3c89a3354fd93712aa6924))


### Documentation

* remove docs ([#839](https://www.github.com/bioconda/bioconda-utils/issues/839)) ([d52810c](https://www.github.com/bioconda/bioconda-utils/commit/d52810c137013e14985c1e7d460cb38e5a49faad))
* support anchors in <details> ([#832](https://www.github.com/bioconda/bioconda-utils/issues/832)) ([2ad8b61](https://www.github.com/bioconda/bioconda-utils/commit/2ad8b61b36a797a289dbc989e2a4d4eae0d95df0))
* update bulk docs to include BioC updates ([#828](https://www.github.com/bioconda/bioconda-utils/issues/828)) ([1301a6c](https://www.github.com/bioconda/bioconda-utils/commit/1301a6c933de8e5db9cdaaf634efb968e3f69175))

## [1.3.0](https://www.github.com/bioconda/bioconda-utils/compare/v1.2.0...v1.3.0) (2022-11-10)


### Features

* Update GLPK pin for BioC 3.16 bulk rebuild ([#825](https://www.github.com/bioconda/bioconda-utils/issues/825)) ([28a4dda](https://www.github.com/bioconda/bioconda-utils/commit/28a4dda0257b436d881da7717a88d75d6bf3067e))

## [1.2.0](https://www.github.com/bioconda/bioconda-utils/compare/v1.1.5...v1.2.0) (2022-11-02)


### Features

* switch data packages to bioconductor-data-packages ([#822](https://www.github.com/bioconda/bioconda-utils/issues/822)) ([5abba86](https://www.github.com/bioconda/bioconda-utils/commit/5abba8609629145cf9f577cd3773f0b58922594f))
* Update bioconda_utils-conda_build_config.yaml ([#824](https://www.github.com/bioconda/bioconda-utils/issues/824)) ([f8c609a](https://www.github.com/bioconda/bioconda-utils/commit/f8c609a4da02ce24870d01bc47ea74de9021e969))


### Bug Fixes

* autobump cache checking on circleci ([954708e](https://www.github.com/bioconda/bioconda-utils/commit/954708ea0bb06b1b076f0b60f32f21f21644c20a))

### [1.1.5](https://www.github.com/bioconda/bioconda-utils/compare/v1.1.4...v1.1.5) (2022-10-15)


### Bug Fixes

* Use newer mulled conda image ([#819](https://www.github.com/bioconda/bioconda-utils/issues/819)) ([1464d18](https://www.github.com/bioconda/bioconda-utils/commit/1464d180e21b59781bb54c8fe49fa78ffa029430))

### [1.1.4](https://www.github.com/bioconda/bioconda-utils/compare/v1.1.3...v1.1.4) (2022-10-13)


### Bug Fixes

* restore from cache on circleci ([#815](https://www.github.com/bioconda/bioconda-utils/issues/815)) ([001d4f8](https://www.github.com/bioconda/bioconda-utils/commit/001d4f8d5e21b30024b3f62566c112570219ed3c))
* update mamba when performing mulled tests ([#818](https://www.github.com/bioconda/bioconda-utils/issues/818)) ([e39cc48](https://www.github.com/bioconda/bioconda-utils/commit/e39cc4893f58785ba63bc455fe082fe9467898d6))

### [1.1.3](https://www.github.com/bioconda/bioconda-utils/compare/v1.1.2...v1.1.3) (2022-10-11)


### Bug Fixes

* Update pyopenssl pinning ([#814](https://www.github.com/bioconda/bioconda-utils/issues/814)) ([e4950b0](https://www.github.com/bioconda/bioconda-utils/commit/e4950b0bb08c298df6d63dda9eafefabdafdc339))
* Use mamba in mulled-build ([#810](https://www.github.com/bioconda/bioconda-utils/issues/810)) ([554e15b](https://www.github.com/bioconda/bioconda-utils/commit/554e15bba587a4f58ff967934a84d6117832cf2d))


### Documentation

* add cbrueffer to core. ([#811](https://www.github.com/bioconda/bioconda-utils/issues/811)) ([cecf50c](https://www.github.com/bioconda/bioconda-utils/commit/cecf50c2388bea487a6ff4b335067a6d11467358))

### [1.1.2](https://www.github.com/bioconda/bioconda-utils/compare/v1.1.1...v1.1.2) (2022-10-08)


### Bug Fixes

* require a more recent pyopenssl ([#809](https://www.github.com/bioconda/bioconda-utils/issues/809)) ([adaebdc](https://www.github.com/bioconda/bioconda-utils/commit/adaebdc2448698efeccff746f4b76307124f20c4))


### Documentation

* Bioconductor data packages ([#802](https://www.github.com/bioconda/bioconda-utils/issues/802)) ([bb84df2](https://www.github.com/bioconda/bioconda-utils/commit/bb84df2d7c1a282a0a42a7cea81e6b20e077650d))
* reflect Jillians leave of the core team in the docs ([#807](https://www.github.com/bioconda/bioconda-utils/issues/807)) ([3e7c12b](https://www.github.com/bioconda/bioconda-utils/commit/3e7c12bd7dae5ff8b4d7b42efc1551f7397dfbec))

### [1.1.1](https://www.github.com/bioconda/bioconda-utils/compare/v1.1.0...v1.1.1) (2022-09-13)


### Bug Fixes

* autobump uses correct version from common.sh ([#803](https://www.github.com/bioconda/bioconda-utils/issues/803)) ([81ba442](https://www.github.com/bioconda/bioconda-utils/commit/81ba4425dcd85c495518a2071d14e694e393d123))
* circleci yaml syntax ([#806](https://www.github.com/bioconda/bioconda-utils/issues/806)) ([3315057](https://www.github.com/bioconda/bioconda-utils/commit/33150577a97e16ab9e9b4c6443fff37fd456f22f))

## [1.1.0](https://www.github.com/bioconda/bioconda-utils/compare/v1.0.1...v1.1.0) (2022-09-11)


### Features

* linter for missing space in dependency version contraints ([#795](https://www.github.com/bioconda/bioconda-utils/issues/795)) ([85ccb23](https://www.github.com/bioconda/bioconda-utils/commit/85ccb2382066f2b7a6faf3911e52ebe1623dfcc7))
* schedule docs on GitHub actions ([#800](https://www.github.com/bioconda/bioconda-utils/issues/800)) ([dde65d0](https://www.github.com/bioconda/bioconda-utils/commit/dde65d000b6fc978158e49ff875f50996a1bed11))
* Update htslib and conda-forge pinnings ([#797](https://www.github.com/bioconda/bioconda-utils/issues/797)) ([162d597](https://www.github.com/bioconda/bioconda-utils/commit/162d5977eb5acec4c378e1831e6e59c0f4872801))


### Documentation

* developer documentation updates ([#792](https://www.github.com/bioconda/bioconda-utils/issues/792)) ([87c16fe](https://www.github.com/bioconda/bioconda-utils/commit/87c16fe334b2aa5ffbe647d3941b3dfc6ebd53df))

### [1.0.1](https://www.github.com/bioconda/bioconda-utils/compare/v1.0.0...v1.0.1) (2022-08-01)


### Bug Fixes

* Fix pinning and networkx in_degree syntax ([#793](https://www.github.com/bioconda/bioconda-utils/issues/793)) ([208d970](https://www.github.com/bioconda/bioconda-utils/commit/208d9709310776fedda719f1eb8911b7e4b05df8))

## [1.0.0](https://www.github.com/bioconda/bioconda-utils/compare/v0.20.0...v1.0.0) (2022-07-31)


### ⚠ BREAKING CHANGES

* update pinnings to python 3.10 (#790)

### Documentation

* index and faqs update ([#786](https://www.github.com/bioconda/bioconda-utils/issues/786)) ([1c2714c](https://www.github.com/bioconda/bioconda-utils/commit/1c2714ca1174ae715af85504784eac54f974bbb2))
* notes on updating bioconda-utils ([#788](https://www.github.com/bioconda/bioconda-utils/issues/788)) ([9078ae3](https://www.github.com/bioconda/bioconda-utils/commit/9078ae38ddec83e5afe908cd67cd5cf0fa2f960b))


### Miscellaneous Chores

* update pinnings to python 3.10 ([#790](https://www.github.com/bioconda/bioconda-utils/issues/790)) ([e4998a9](https://www.github.com/bioconda/bioconda-utils/commit/e4998a95ccabb5cdc83a58793b645509339ae650))

## [0.20.0](https://www.github.com/bioconda/bioconda-utils/compare/v0.19.4...v0.20.0) (2022-06-23)


### Features

* update mulled-test conda to 4.12 ([#780](https://www.github.com/bioconda/bioconda-utils/issues/780)) ([1934fcb](https://www.github.com/bioconda/bioconda-utils/commit/1934fcb8259b9d33b885b3c9031938f67ac4d1b9))


### Bug Fixes

* create missing config dir ([#777](https://www.github.com/bioconda/bioconda-utils/issues/777)) ([da0a3e4](https://www.github.com/bioconda/bioconda-utils/commit/da0a3e419b765f50f18fd1d6fce58dd2b83e85f1))
* duplicate logging ([#778](https://www.github.com/bioconda/bioconda-utils/issues/778)) ([cf36bf4](https://www.github.com/bioconda/bioconda-utils/commit/cf36bf4e1b097bdefc59aee316e32e7853ba9f18))
* find_best_bioc_version test ([#779](https://www.github.com/bioconda/bioconda-utils/issues/779)) ([c132758](https://www.github.com/bioconda/bioconda-utils/commit/c132758bf9bf43e5ef12636108b8c339652863dd))
* wrong usage of lstrip in ellipsize_recipes ([#737](https://www.github.com/bioconda/bioconda-utils/issues/737)) ([afb4006](https://www.github.com/bioconda/bioconda-utils/commit/afb4006310dc668ba1f14101cceb45bebb054efb))


### Documentation

* minor comment ([#785](https://www.github.com/bioconda/bioconda-utils/issues/785)) ([dadf9ac](https://www.github.com/bioconda/bioconda-utils/commit/dadf9ac2e1ed1339c638ad73210f464c49093a45))
* overhaul front page ([#781](https://www.github.com/bioconda/bioconda-utils/issues/781)) ([5640a66](https://www.github.com/bioconda/bioconda-utils/commit/5640a660f714ca8dd29f4c0e62270519eeaacf25))
* remove bot from api docs ([#774](https://www.github.com/bioconda/bioconda-utils/issues/774)) ([e940def](https://www.github.com/bioconda/bioconda-utils/commit/e940defb21d8fcf997792c1538e063f7d3b69a49))
* update guidelines.rst to mention grayskull ([#771](https://www.github.com/bioconda/bioconda-utils/issues/771)) ([cdc818e](https://www.github.com/bioconda/bioconda-utils/commit/cdc818e509fe71d9fd5158e6b5397121a9a9a0fc))

### [0.19.4](https://www.github.com/bioconda/bioconda-utils/compare/v0.19.3...v0.19.4) (2022-04-30)


### Bug Fixes

* fix problematic docs ([#769](https://www.github.com/bioconda/bioconda-utils/issues/769)) ([44d6d2d](https://www.github.com/bioconda/bioconda-utils/commit/44d6d2d36df13b450684668bc86ce2a85f44a63a))

### [0.19.3](https://www.github.com/bioconda/bioconda-utils/compare/v0.19.2...v0.19.3) (2022-04-12)


### Bug Fixes

* Don't use conda build --output for finding output file names in the docker container ([#766](https://www.github.com/bioconda/bioconda-utils/issues/766)) ([bdb6c67](https://www.github.com/bioconda/bioconda-utils/commit/bdb6c672f1f2ddd5c423e2448f74cb49283daf86))
* https prompts to password, ssh to the rescue ([#762](https://www.github.com/bioconda/bioconda-utils/issues/762)) ([6282f2d](https://www.github.com/bioconda/bioconda-utils/commit/6282f2dc2a2ef5c8f0929674a1bcf397af13ca53))

### [0.19.2](https://www.github.com/bioconda/bioconda-utils/compare/v0.19.1...v0.19.2) (2022-04-07)


### Bug Fixes

* don't use conda build to get the output file list ([#764](https://www.github.com/bioconda/bioconda-utils/issues/764)) ([f6c7b6f](https://www.github.com/bioconda/bioconda-utils/commit/f6c7b6f2e469bfa6c12e072b3b2f1aa7efa0cc72))
* Use mambabuild for generating the output file list ([43c22aa](https://www.github.com/bioconda/bioconda-utils/commit/43c22aa5c970b3627c0815d50190d51e5aa161e0))

### [0.19.1](https://www.github.com/bioconda/bioconda-utils/compare/v0.19.0...v0.19.1) (2022-03-25)


### Bug Fixes

* loosen jinja2 requirements to enable installation on OSX ([#759](https://www.github.com/bioconda/bioconda-utils/issues/759)) ([7ebe4ae](https://www.github.com/bioconda/bioconda-utils/commit/7ebe4aec07ba0577c9b7726255f09866880b698c))

## [0.19.0](https://www.github.com/bioconda/bioconda-utils/compare/v0.18.6...v0.19.0) (2022-03-23)


### Features

* update dependencies and switch to boa/mambabuild ([#755](https://www.github.com/bioconda/bioconda-utils/issues/755)) ([81a5292](https://www.github.com/bioconda/bioconda-utils/commit/81a529263e8f51f279b6f48d212b4720a7ed3b73))

### [0.18.6](https://www.github.com/bioconda/bioconda-utils/compare/v0.18.5...v0.18.6) (2022-03-20)


### Bug Fixes

* The dependency graph should use the run-time requirements too! ([#756](https://www.github.com/bioconda/bioconda-utils/issues/756)) ([c49b638](https://www.github.com/bioconda/bioconda-utils/commit/c49b6384356f525b4f93a668fc9cd198004ce1bc))

### [0.18.5](https://www.github.com/bioconda/bioconda-utils/compare/v0.18.4...v0.18.5) (2022-02-24)


### Bug Fixes

* Update to the most recent conda-build so git_url works again ([#753](https://www.github.com/bioconda/bioconda-utils/issues/753)) ([4eb01c5](https://www.github.com/bioconda/bioconda-utils/commit/4eb01c569999e1bdafb02ebbd7a3677910da0596))
* Update htslib pinning to 1.15

### [0.18.4](https://www.github.com/bioconda/bioconda-utils/compare/v0.18.3...v0.18.4) (2022-02-21)


### Bug Fixes

* removing tag hard-coding and use tag_name for docker container ([#749](https://www.github.com/bioconda/bioconda-utils/issues/749)) ([a8e750c](https://www.github.com/bioconda/bioconda-utils/commit/a8e750c72a70e63f26f6ed2cb83f1cc9478338d9))

### [0.18.3](https://www.github.com/bioconda/bioconda-utils/compare/v0.18.2...v0.18.3) (2022-02-21)


### Bug Fixes

* hard-code tag to fix docker container ([#747](https://www.github.com/bioconda/bioconda-utils/issues/747)) ([79946cd](https://www.github.com/bioconda/bioconda-utils/commit/79946cdba71fabac40eae60c1f513c878c85d71b))

### [0.18.2](https://www.github.com/bioconda/bioconda-utils/compare/v0.18.1...v0.18.2) (2022-02-21)


### Bug Fixes

* image tag is screwed up ([#745](https://www.github.com/bioconda/bioconda-utils/issues/745)) ([3feb6d0](https://www.github.com/bioconda/bioconda-utils/commit/3feb6d01d6eeb606b77a5eb74b1f2240c5f48fa7))

### [0.18.1](https://www.github.com/bioconda/bioconda-utils/compare/v0.18.0...v0.18.1) (2022-02-21)


### Bug Fixes

* missing container ([#743](https://www.github.com/bioconda/bioconda-utils/issues/743)) ([caf6680](https://www.github.com/bioconda/bioconda-utils/commit/caf6680b5caa4443c80074561d96ff2ac3e072b3))

## 0.18.1

### Bug Fixes

* Sync libdeflate pinning with conda-forge

## [0.18.0](https://www.github.com/bioconda/bioconda-utils/compare/v0.17.10...v0.18.0) (2022-02-20)


### Features

* update conda pinnings and build docs (xref [#736](https://www.github.com/bioconda/bioconda-utils/issues/736)) ([#740](https://www.github.com/bioconda/bioconda-utils/issues/740)) ([53db163](https://www.github.com/bioconda/bioconda-utils/commit/53db1631cdc197922c8b5dd4d038420f4ac0b3c0))


### Bug Fixes

* allow pkg_dir to be empty by creating a real conda channel there ([#738](https://www.github.com/bioconda/bioconda-utils/issues/738)) ([276873d](https://www.github.com/bioconda/bioconda-utils/commit/276873d81a1edd2e7e492cbfc83d0184eee70d07))
