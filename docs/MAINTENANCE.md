# Cheatsheet for DL4MicEverywhere maintainers

The information in this file is not part of DL4MicEverywhere userguide but for the team to get quick guides on how to interact with DL4MicEverywhere development

## Running CI actions from Linux Workstaiton
In the terminal
```
bash actions-runner/run.sh
```
The output of these actions can be seen here: https://github.com/HenriquesLab/DL4MicEverywhere/settings/actions/runners

## Manually publishing a specific Docker Image to Docker Hub
Run the following GitHub action by clicking on **Run workflow** and adding the path to the specific notebook `configuration.yaml`: https://github.com/HenriquesLab/DL4MicEverywhere/actions/workflows/build_docker_images_aux.yml

Published versioned tags are treated as immutable. The workflow performs a Docker Hub pre-build check before any image build starts. If the exact `docker_hub_image` tag and its `-gpu` tag already exist, the workflow stops immediately rather than overwriting them; if only one of them exists, only the other one is built. To publish a change to an existing version, update the notebook version or DL4MicEverywhere version first so `configuration.yaml` produces a new tag, then run the publishing workflow again. The `*-latest` alias is intentionally allowed to move to the newest published version.

If the image of one architecture fails, the run is marked as failed, but the images that passed are still published. This is intended. A missing GPU image can be published later for the same version, but a missing AMD64 or ARM64 image needs a new version: see [Releasing an architecture that failed](AUTOMATED_NOTEBOOK_STATUS.md#releasing-an-architecture-that-failed).

## Update the list of published versions
The **Version** list of the GUI is read from `.tools/.cache/.cache_versioning`. An action updates this file from Docker Hub once a day, so a newly published version appears on `main` the next day. To update it sooner, for example before a release, run the [Update cache file action](https://github.com/HenriquesLab/DL4MicEverywhere/actions/workflows/update_cache_versioning.yml). If Docker Hub does not return every tag, the action fails and the file is not changed.

## Keep ZeroCostDL4Mic synchronised with DL4MicEverywhere
When updating a notebook in ZeroCostDL4Mic one should ensure that the version is updated in the following files: 
- Notebook itself (in load dependencies and desirably, in the change log at the end of the notebook)
- [Latest Notebook Version (CSV)](https://github.com/HenriquesLab/ZeroCostDL4Mic/blob/master/Colab_notebooks/Latest_Notebook_versions.csv)
- If needed, the respective [requirements file](https://github.com/HenriquesLab/ZeroCostDL4Mic/tree/master/requirements_files) should be updated
- [Manifest YAML](https://github.com/HenriquesLab/ZeroCostDL4Mic/blob/master/manifest.bioimage.io.yaml), in the `version` field of the notebook (specified as `application`) and in the `notebook_version` field inside the `config/dl4miceverywhere` field

These changes will trigger the GitHub action to update DL4MicEverywhere accordingly, which usually runs at night. Yet, one could run it manually with the [Check ZeroCost Versions action](https://github.com/HenriquesLab/DL4MicEverywhere/actions/workflows/check_zerocost_versions.yml)

## Choosing an adequate CUDA-CUDnn combination
- Decide an ubuntu version (e.g., `22.04`)
- Decide an initial CUDA version (e.g., `12`)
- Check among NVIDIA's Docker images, which are available for that CUDA and Ubuntu versions: https://hub.docker.com/r/nvidia/cuda (e.g., `12.2.0-devel-ubuntu22.04` will allow CUDA `12.2.0`)
- Check a CUDnn version available based on the Ubuntu and CUDA version chosen: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2204/x86_64/ (e.g., CUDnn `8.9.6.50`)
