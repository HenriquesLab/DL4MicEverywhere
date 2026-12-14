# How to make a new release?

1. First, merge a change that sets the new `version` in `construct.yaml` and adds a Markdown file to the CHANGELOG folder.

    * The name of the Markdown file should follow the version `X.X.X` format (e.g., `2.0.1.md`).
    * Everything you write in this file will appear in the release notes.
    * The Docker image tags are computed from `version` in `construct.yaml`, and published tags are never replaced, so a new version is the only way merged fixes reach users.

2. Then create the release on GitHub with the regular **Draft a new release** form:

    <img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/INTERNAL_DOCUMENTATION/Draft_new_release.png" alt="Regular draft new release." width="60%" height="60%" />

    * Tag: the version (e.g., `2.0.1`), created on publish from `main`.
    * Title: `DL4MicEverywhere v2.0.1`. Notes: paste the CHANGELOG file.
    * Mark it as the latest release and publish it.

3. Publishing starts the CI:
    * **Build and push all Docker Images** and **Update repository version and docker tag on configuration files** rebuild and record every notebook image under the new version.
    * The new tag starts **Build and publish ZIPs when release**, which builds the standalone launchers (Linux and Windows) and attaches them to the release. The title and notes you wrote are kept.

Pushing the tag yourself (see below) also works for the launchers: the CI then creates the release, named `DL4MicEverywhere vX.X.X`, with the CHANGELOG file as its notes. The CI fails if that file does not exist. But GitHub does not start other workflows from a release that a workflow created with its own token, so in that case start **Build and push all Docker Images** and **Update repository version and docker tag on configuration files** by hand from the Actions tab.

## Create a tag on GitHub

### Use the terminal

First of all you need to create the new tag:

```bash
git tag X.X.X
```

This will create a local tag with the current state of the branch you are on. When pushing to your remote repository, tags are NOT included by default. You will need to explicitly say that you want to push your tags to your remote repository.

You can push all the tags:

```bash
git push origin --tags
```

Or a single tag:
```bash
git push origin X.X.X
```

### Use GitHub Desktop

You can read the amazing [official GitHub documentation](https://docs.github.com/en/desktop/managing-commits/managing-tags-in-github-desktop) on how to manage tags.