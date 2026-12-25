# Install Vector DB and verify a release

This guide covers [Vector DB 0.1.7](sdk.md#changes-in-017). Each channel publishes independently. Check the version on the linked registry before installing. For the previous version, see the [0.1.6 quickstart](https://github.com/andrei-tara/vector-db/blob/v0.1.6/docs/quickstart.md).

| What you need | Where to get it | How to use it |
| --- | --- | --- |
| Python 3.10+ | [PyPI 0.1.7.post1](https://pypi.org/project/vector-db-py/0.1.7.post1/) | `python -m pip install vector-db-py==0.1.7.post1` then [import `vector_db`](quickstart.md#python) |
| Java 17+ | [Maven Central 0.1.7](https://central.sonatype.com/artifact/io.github.andrei-tara/vector-db/0.1.7) | [Maven or Gradle](https://github.com/andrei-tara/vector-db/blob/v0.1.7/bindings/java/README.md#install-from-maven-central) resolves `io.github.andrei-tara:vector-db:0.1.7` and JNA |
| Node.js 18+ and TypeScript | [npm 0.1.7](https://www.npmjs.com/package/@andrei-tara/vector-db/v/0.1.7) | `npm install @andrei-tara/vector-db@0.1.7` |
| Command line | [GitHub v0.1.7](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.7) | Extract the ZIP or tar.gz for your platform and [run a local query](quickstart.md#cli) |
| C library and header | [Source build](sdk.md#build) | Link the [C SDK](sdk.md#sessions-and-c-integration) from your install prefix |

**Node.js.** Import with `require("@andrei-tara/vector-db")`. Follow the [quickstart](quickstart.md#nodejs-and-typescript) for an example or [transfer the npm tarball](quickstart.md#offline-nodejs-installation) for offline installation.

## Which files should I download?

Use Windows x64, macOS 11+ on Intel or Apple Silicon, or Linux x64/ARM64 with glibc 2.28+. The prebuilt Linux packages target glibc. For Alpine or an unsupported CPU, start with the [build instructions](sdk.md#build).

- **Python.** Version 0.1.7.post1 fixes the PyPI minimum Python version. Run `python -m pip install vector-db-py` in a fresh environment. Python 3.10 selects the `py3-none` ctypes wheel. Compatible CPython 3.11+ installations prefer the `cp311-abi3` extension. Both use the original 0.1.7 engine.
- **Java.** Use the ordinary JAR through a dependency manager. JNA loads the library for your CPU from the JAR. To run without a dependency manager, [download the standalone JAR](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.7), which includes JNA.
- **GitHub.** A universal SDK archive includes every listed platform. Smaller platform-specific files target one OS and CPU combination, except macOS universal binaries, which contain both architectures. Choose a release asset instead of GitHub's automatically generated source ZIP if you need a compiled program.

Verify the SHA-256 **before renaming or extracting** a file. Use [the matching manifest and local hash command](quickstart.md#download-vector-db). Maven Central provides adjacent checksums and detached signatures. PyPI shows the hash under each file's details.

## Upgrade and troubleshoot

| Symptom | What to check |
| --- | --- |
| An earlier Python dependency no longer resolves | The old PyPI project was removed. Replace the dependency with `vector-db-py` and update imports to `vector_db`. Use [the tagged quickstart](https://github.com/andrei-tara/vector-db/blob/v0.1.3/docs/quickstart.md) only to reproduce the earlier GitHub build. |
| pip reports no matching distribution | Run `python -m pip --version` and `python --version` in the same environment. Check the minimum Python version, OS, CPU and libc above. |
| Node cannot find the module or addon | Confirm `npm ls @andrei-tara/vector-db` in the project directory. Check the local tarball path and `node -p "process.platform + ' ' + process.arch"`. Keep the addon beside its packaged shared library. |
| Java reports a missing JNA class | Resolve the Maven dependency with its runtime dependencies or use the standalone JAR. Replace the earlier artifact instead of loading both versions. Java imports remain under `io.github.andrei_tara.vectordb`. |
| Java cannot load a native library | Check the JVM architecture and permission to extract and load libraries from the temporary directory. |
| A checksum differs | Stop. Check the release tag and original filename, download the matching file and manifest again, and [report a persistent mismatch](https://github.com/andrei-tara/vector-db/issues). |

For support, include the package version, installation command, OS, architecture, runtime version and a minimal reproducer. Remove private documents, registry credentials and internal paths from logs.

## Release checklist

For maintainers preparing the **next version**. An edit to a repository README does not change a previously uploaded wheel, tarball or Maven artifact.

1. **Match the source and versions.** Record the source commit. Compare the Python project version, npm version and Gradle version. A Python packaging correction can add a `.postN` suffix to the same base version. Check that the POM's SCM tag or commit exists. Compare registry listings before uploading. Keep previous versions intact.
2. **Prepare the listing content.** Update the files below. Use public, absolute links for package pages. Check the actual PyPI description, npm README, Maven POM and Javadoc after publication. Check each registry independently because the release files may differ from the checkout. Run examples in an empty project twice to check creation and reopening.
3. **Build and verify.** Run the [archive workflow](../.github/workflows/release.yml) in build-only mode. Check all four native builds, assembly and all five verification runners. Use the [packaging commands](sdk.md#prepare-packages-for-pypi-and-npm) for local checks. Verify that each checksum manifest covers the intended files.
4. **Publish each channel separately.** Use the authorized publishing environment. Restrict credentials to the intended registry. Verify upstream status after a timeout before retrying. Never put tokens or signing keys in release files or logs.
5. **Verify public installs.** Use a clean environment outside the checkout. Resolve the exact new version from the public registry, check the hashes and run the [document examples](quickstart.md). For Maven, exclude `mavenLocal()`. For npm, check the installed version and lockfile integrity against the tarball. Verify the CLI with its bundled files. Mark only confirmed channels as available and update the table above.

| Channel | Listing source | Check before publishing |
| --- | --- | --- |
| PyPI | [Project metadata](../bindings/python/pyproject.toml) and [Python README](../bindings/python/README.md) | The [custom wheel builder](../tools/package_sdks.py) must carry the Markdown, project URLs and license files. Check that all eight wheels share the project's `Requires-Python` before the first upload. Run `twine check --strict` on all eight registry wheels. Inspect the Python requirement for every file on the [simple index](https://pypi.org/simple/vector-db-py/). Test ordinary pip installs on Python 3.10 and 3.11+. |
| npm | [Manifest](../bindings/node/package.json) and [Node README](../bindings/node/README.md) | Inspect `tar -tzf FILE.tgz` for README, declarations, license notices and native libraries. Dry-run the universal tarball. Publish only the intended package name after confirming publish permissions. |
| Maven Central | [Gradle POM](../bindings/java/build.gradle) and [package Javadoc](../bindings/java/src/main/java/io/github/andrei_tara/vectordb/package-info.java) | Check coordinates, project and SCM links, developer, license, JNA dependency, sources, signatures and checksums. Open the Javadoc JAR and verify the package summary links to the bundled `doc-files/FullApi.java` example. [Build the bundle](sdk.md#prepare-the-maven-central-bundle). |
| GitHub | [Release workflow](../.github/workflows/release.yml) and [archive builder](../tools/assemble_release.py) | Review the draft against the tag. Include changes, compatibility, upgrade notes, working install commands, the asset map and checksum instructions. List registry links only after confirming public access. |

### Official guidance

[Python package descriptions](https://packaging.python.org/en/latest/guides/making-a-pypi-friendly-readme/) · [Python metadata](https://packaging.python.org/en/latest/specifications/core-metadata/) · [npm READMEs](https://docs.npmjs.com/about-package-readme-files/) · [npm manifest](https://docs.npmjs.com/cli/v11/configuring-npm/package-json/) · [Maven Central requirements](https://central.sonatype.org/publish/requirements/) · [GitHub releases](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)
