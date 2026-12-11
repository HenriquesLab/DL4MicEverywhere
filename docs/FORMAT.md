# Format of YAML Configuration Files for DL4MicEverywhere

DL4MicEverywhere follows the [standards](https://bioimage.io/docs/#/bioimageio_model_spec) of the [BioImage Model Zoo](https://bioimage.io/#/). 

Each notebook is described using a `configuration.yaml` file with the metadata of the notebook as well as the parameters required for Docker container creation. A [collection of configuration files](https://github.com/HenriquesLab/DL4MicEverywhere/tree/main/notebooks) for different versioned notebooks is already available. This collection is also versioned and tested through continuous integration pipelines. The users have also the flexibility to create and use their own configurations locally for their notebooks. 

The structure of these YAML file is the same as in the BioImage Model Zoo with an additional field inside the `config` field:

* **`config`**:
    * **`dl4miceveryhwere`**:
        * **`notebook_url`**: The URL to the Jupyter notebook that is stored in the Docker image.
        * **`requirements_url`**: The real URL of the human-readable dependency specification used as source/provenance. For GitHub raw URLs, bundled configurations should use an immutable full commit SHA. DL4MicEverywhere keeps a sibling committed `requirements.txt` as the deterministic build input and automatically derives one lock per architecture beside it (`requirements.lock.txt` for amd64, `requirements.arm64.lock.txt` for arm64); the locks are not listed in the YAML and are the only dependency files installed in the Docker image.
        * **`cuda_version`**: The CUDA version in the Docker image. The CUDA version is used to pull the Ubuntu image from Docker Hub (from [Nvidia](https://hub.docker.com/r/nvidia/cuda) if GPU is selected). Its version (and the `ubuntu_version`) should be one from the following [list](https://gitlab.com/nvidia/container-images/cuda/blob/master/doc/supported-tags.md).
        * **`cudnn_version`**: The cuDNN (CUDA Deep Neural Network) library's version in the Docker image. The cuDNN version is used for the installation of libraries that will allow the training of Deep Neural Networks(if GPU is selected). The version of cuDNN is related with the CUDA version, therefore it will need to be a specific version that is determined by the libcudnn library in [Ubuntu 20.04](https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2004/x86_64/) or [Ubuntu 22.04](https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2204/x86_64/).
        * **`ubuntu_version`**: The Ubuntu version for the operating system in the Docker image. This version contributes to the logical Docker base-image tag (from [Nvidia](https://hub.docker.com/r/nvidia/cuda) if GPU is selected and from [Ubuntu](https://hub.docker.com/_/ubuntu) otherwise). DL4MicEverywhere resolves that tag through `.tools/base_images.lock.yaml` and builds from its immutable digest. The selected Ubuntu version must be among the supported tags.
        * **`python_version`**: The installed Python version in the docker image.
        * **`sections_to_remove`**: The sections from the ZeroCostDL4Mic style notebook that are removed. Must be separated by spaces and follow the X.X. format. To keep all the sections, leave this argument empty; you still need to declare it. The remaining headings are renumbered, and explicit references such as "section 3.3", "sections 1 - 4" or "(see 5.)" in the text, in printed messages and in comments are renumbered with them (code itself is never changed). A reference to a removed section is kept with the note "of the original Colab notebook, which DL4MicEverywhere does not need", and a number that does not exist in the original notebook is marked "of the original ZeroCostDL4Mic notebook". The version log keeps its original numbers, with a note saying so. A published image keeps the notebook it was built with; these corrections reach users with the next DL4MicEverywhere version's images or a local build.
        * **`description`**: A single-line description of the notebook that is shown in the GUI.
        * **`notebook_version`**: The version of the notebook in `notebook_url`. For [ZeroCostDL4Mic notebooks](https://github.com/HenriquesLab/DL4MicEverywhere/tree/main/notebooks/ZeroCostDL4Mic_notebooks) the version is taken from the [ZeroCostDL4Mic GitHub repository](https://github.com/HenriquesLab/ZeroCostDL4Mic/tree/master).
        * <span style="color:white"> *[optional]*</span> **`architectures`**: The architectures the Docker image is built for, separated by commas or spaces: `amd64` (Intel/AMD computers) and `arm64` (ARM computers such as Apple Silicon Macs). Without this attribute both are built. Set it to `amd64` when the notebook's packages are not published for ARM (for example TensorFlow older than 2.10); no ARM64 lock or image is then expected, and the launcher tells ARM users that the notebook is not available for their computer. See [Dependency Locks](DEPENDENCY_LOCKS.md#architectures).
        * <span style="color:white"> *[optional]*</span> **`dl4miceverywhere_version`**: The DL4MicEverywhere version. Normally, this argument will be automatically generated when the `configuration.yaml` file is added or modified. The version is taken from the [construct.yaml](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/construct.yaml) file. But in case you want to create and use your own configuration, this attribute is not needed (it can impact the tag of the Docker image).
        * <span style="color:white"> *[optional]*</span> **`docker_hub_image`**: The name of the created Docker image. This name is used to check if there is an existing image on the [DockerHub repository from henriqueslab](https://hub.docker.com/repository/docker/henriqueslab/dl4miceverywhere/general). Normally, this argument ise automatically generated when the `configuration.yaml` file is added or modified. The value is a combination of the notebook name, the `notebook_version` and the `dl4miceverywhere_version` (e.g. `care_2d_zerocostdl4mic-z1.15.2-d1.0.0`, being `care_2d_zerocostdl4mic` the name of the notebook, `z` indicating that is a ZeroCostDL4MicEverywhere notebook, `1.15.2` is the version of the notebook and `1.0.0` the version of the DL4MicEverywhere repository). If you want to create and use your configuration, this attribute is not needed. The tag will be generated from the available information on the `configuration.yaml` file.

As an example, here is the specific DL4MicEverywhere `config` field for the `configuration.yaml` file of CARE 2D notebook:

```
config:
  dl4miceverywhere:
    notebook_url: https://raw.githubusercontent.com/HenriquesLab/ZeroCostDL4Mic/481a3f3e2e1692dc27aa22f4ef3986f455ed3245/Colab_notebooks/CARE_2D_ZeroCostDL4Mic.ipynb
    requirements_url: https://raw.githubusercontent.com/HenriquesLab/ZeroCostDL4Mic/481a3f3e2e1692dc27aa22f4ef3986f455ed3245/requirements_files/CARE_2D_requirements_simple.txt
    cuda_version: 11.8.0
    cudnn_version:  8.6.0.163
    ubuntu_version: '22.04'
    python_version: '3.10'
    sections_to_remove: 1.1. 1.2. 2. 6.3.
    description: CARE_2D_DL4Mic is the conversion of the 2D CARE from ZeroCostDL4Mic. 
    notebook_version: 1.15.2
    dl4miceverywhere_version: 1.0.0
    docker_hub_image: care_2d_zerocostdl4mic-z1.15.2-d1.0.0
```
The generated lock is stored beside this configuration by convention; there is no lock URL to maintain. See [Dependency Locks](DEPENDENCY_LOCKS.md).

Find the complete file [here](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/notebooks/ZeroCostDL4Mic_notebooks/CARE_2D_DL4Mic/configuration.yaml). 
