# Contributing to DL4MicEverywhere 

We welcome contributions to help improve and expand DL4MicEverywhere! Here are some ways you can get involved:

## Reporting bugs and issues

If you encounter any bugs or problems with the software, please open a GitHub issue detailing the problem. Include steps to reproduce the issue if applicable. Screenshots are also helpful. This provides a trackable way to get things fixed.

## Suggesting new features

Have an idea for a new feature or improvement? Open an issue to describe your proposal and start a discussion. Focus on the problem to be solved rather than prescribing a specific implementation. 

## Contributing code

Code contributions are welcome via pull requests. Please follow these guidelines:

- Fork the repo and create a new branch for your contribution
- Write clear, concise commit messages documenting your changes 
- Ensure your code follows existing style and conventions
- Add/update any relevant documentation like docstrings, comments etc
- Open a PR with details on the change and tag reviewers

Ensure your code passes all existing tests and linting checks. Adding new test cases is highly encouraged.

## Adding new notebooks

If you wish to contribute a new Jupyter notebook to DL4MicEverywhere, kindly adhere to the following guidelines:

- First have a look at the [Notebook Types](docs/NOTEBOOK_TYPES.md) to understand the different types of notebooks supported.
- The contribution guidelines for notebooks are similar to those of [ZeroCostDL4Mic](https://github.com/HenriquesLab/ZeroCostDL4Mic/wiki/How-to-contribute/)
- The notebooks should be self-explanatory and do not require end users to have coding expertise to run them. They should include a graphical user interface (GUI) for easy parameter configuration by users. You can refer to the [U-Net 2D](https://github.com/HenriquesLab/ZeroCostDL4Mic/blob/master/Colab_notebooks/U-Net_2D_ZeroCostDL4Mic.ipynb) notebook as an example.
- The notebooks should include comprehensive documentation and instructions. They should also acknowledge and cite any related publications.

Once you have a working notebook, create a notebook directory under the appropriate `notebooks/` category and use an existing `configuration.yaml` as a template. Specify an immutable notebook URL and the Python/Ubuntu/CUDA metadata. Add a sibling `requirements.txt` containing the direct dependencies and intentional constraints. Set `requirements_url` to the real immutable source URL for that dependency specification (prefer a full Git commit SHA for GitHub raw URLs); do not hand-maintain transitive dependency pins. DL4MicEverywhere uses the committed sibling `requirements.txt` as the deterministic build input while retaining the URL as provenance.

DL4MicEverywhere stores the generated locks beside `configuration.yaml`: `requirements.lock.txt` (amd64) and `requirements.arm64.lock.txt` (arm64). The lock location is automatic and must not be added as another YAML URL. The dependency-lock workflow resolves exact transitive versions and hashes for both architectures, commits the generated locks, and then starts the image build; release builds never resolve dependencies themselves. If a notebook's packages do not exist for ARM computers, add `architectures: amd64` to its `configuration.yaml`. See [Dependency Locks](docs/DEPENDENCY_LOCKS.md) for the maintenance model.

Base-image digests are maintained centrally in `.tools/base_images.lock.yaml`. Contributors continue to edit only the modular Ubuntu/CUDA values in `configuration.yaml`; automation adds any newly required immutable image digests. Existing base-image pins are refreshed only through the explicit maintenance workflow. See [Base Image Locks](docs/BASE_IMAGE_LOCKS.md).

Open a PR with the notebook configuration and dependency input changes. Automated workflows handle lock maintenance, image building, and testing. Publishing workflows refuse to overwrite an existing versioned Docker Hub tag: if the calculated `docker_hub_image` is already published, update the notebook/DL4MicEverywhere version so a new tag is generated before rebuilding. Each architecture is tested separately, and the images that pass are published even if another one fails. See the [publication policy](docs/AUTOMATED_NOTEBOOK_STATUS.md#publication-policy).

Consider first contributing the base notebook to [ZeroCostDL4Mic](https://github.com/HenriquesLab/ZeroCostDL4Mic) and then benefit from our automated conversion process.

## Helping with documentation

The docs could always use improvement! Spelling/grammar fixes, clarifications, new sections etc. Just open PRs against the `docs/` files. 

## Engaging with the community

Join the discussions on GitHub issues and PRs. Share your experience and expertise. Help new users get started. The more people engaged, the better this resource becomes!

## Authorship Expectations

The default way to recognize contributions is via the [contributors](https://github.com/HenriquesLab/DL4MicEverywhere/graphs/contributors) section of the repository. The attribution of authorship to future publications derived from the DL4MicEverywhere project are not given "automatically" to contributors and follow the guidelines:

- Authorship roles and expectations are discussed early on in the project and ultimately decided by the senior project leads (Ricardo Henriques and Estibaliz Gomez de Mariscal). This is often an ongoing conversation throughout the project, as roles and contributions may change over time.  
- All authors are expected to contribute significantly to the project. This includes conception, design, development of functionality, data acquisition, analysis and interpretation, and drafting and revising the manuscripts. These contributions are done with prior discussion and agreement of the senior project lead and core development team.

## Code of Conduct

Please note that this project follows a [Contributor Code of Conduct](https://www.contributor-covenant.org/version/2/1/code_of_conduct/). By participating in this project you agree to abide by its terms.

Thank you for considering contributing to DL4MicEverywhere!