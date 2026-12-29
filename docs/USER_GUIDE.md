# DL4MicEverywhere User Guide

DL4MicEverywhere is a user-friendly platform that allows you to run deep learning notebooks for microscopy imaging analysis on your local machine or remote infrastructure. This guide will walk you through the steps to get started.

# Installation

## Download DL4MicEverywhere Repository:

* **Option 1**: Download the last version of DL4MicEverywhere from GitHub's repository (use this if on Windows):

    1. Download a ZIP file of the DL4MicEverywhere repository by clicking [here](https://github.com/HenriquesLab/DL4MicEverywhere/archive/refs/heads/main.zip).

    2. Unzip the downloaded file and go to the DL4MicEverywhere folder. 

* **Option 2**: Download from the terminal using git:

    > ⚠️: **IMPORTANT**:
    > `git` must be installed. If not, follow the [official installation steps](https://git-scm.com/book/en/v2/Getting-Started-Installing-Git).

    > ℹ️ **NOTE**:
    > You need to be located in the folder where you want to download the DL4MicEverywhere repository.

    ```
    git clone https://github.com/HenriquesLab/DL4MicEverywhere.git
    cd DL4MicEverywhere
    ```

## Run DL4MicEverywhere for the first time:

On the first run, DL4MicEverywhere checks the required host software and installs supported missing components when possible. Administrator privileges are not always required. In particular, current Docker Desktop versions support a per-user Windows installation without elevation. Enabling WSL 2 for the first time remains a Windows machine-level operation and may require Administrator privileges.

DL4MicEverywhere comes packaged with an executable for each operating system. Double-click on the one that has the same name as your system (e.g., `Windows_launch` for Windows operating systems). This automatic requirements installation will be different on each operative system:

<details>
<summary>On MacOs:</summary>
    
> ⚠️ **First launch: "Apple could not verify MacOS_launch.command"**
> A ZIP download marks every extracted file as downloaded from the Internet, and macOS blocks the first double-click of the unsigned launcher. Approve it once:
> 1. Click **Done** in the warning (not *Move to Bin*).
> 2. Open **System Settings > Privacy & Security**, scroll to the message about `MacOS_launch.command` and click **Open Anyway**, then confirm.
>
> Alternatively, remove the download mark from the whole folder in Terminal: `xattr -dr com.apple.quarantine /path/to/DL4MicEverywhere`. Copies downloaded with `git clone` are not marked and open directly. Only the first launch is affected.

The macOS launcher performs a native prerequisite check before starting the shared DL4MicEverywhere application:

1. **Homebrew:** if Homebrew is missing, DL4MicEverywhere runs Homebrew's official installer. Both Apple Silicon (`/opt/homebrew`) and Intel (`/usr/local`) default prefixes are supported without editing your shell profiles.
2. **Tcl/Tk:** if no current `wish` is available, the launcher installs Homebrew's `tcl-tk` package and adds its executable directory only to the current DL4MicEverywhere process environment. The outdated Tcl/Tk 8.5 bundled with macOS (`/usr/bin/wish`) is not used: recent macOS versions refuse to launch it.
3. **Docker Desktop:** if `/Applications/Docker.app` is missing, DL4MicEverywhere downloads the current architecture-specific installer from Docker's official stable endpoint, verifies the DMG with macOS, and runs Docker's installer. macOS may request an administrator password for this installation step. DL4MicEverywhere does **not** accept Docker's license on your behalf; Docker Desktop presents its terms on first launch.
4. **Docker readiness:** if Docker Desktop is installed but not running, DL4MicEverywhere offers to open it and waits for the engine. On a first launch, complete Docker Desktop's onboarding/license window if it appears.
5. **No unnecessary reboot:** Homebrew, Tcl/Tk, and Docker Desktop setup do not force a Mac restart. The GUI opens as soon as the prerequisites are ready.

The macOS wrapper also preserves DL4MicEverywhere's controlled outcomes, so normal close/update/cancel operations and known failures are shown with specific messages instead of immediately closing Terminal.

</details>

<details>
<summary>On Windows:</summary>

The Windows launcher now performs the checks in a safe order: WSL/Ubuntu first, Docker Desktop second, Docker-to-WSL integration third, then DL4MicEverywhere.

1. **WSL 2 and Ubuntu:**

   DL4MicEverywhere checks WSL before Ubuntu and Docker Desktop. Docker Desktop currently requires WSL 2.1.5 or later. If WSL is missing, the launcher offers Microsoft's official `wsl --install --no-distribution` flow; if WSL is outdated, it offers `wsl --update`. The launcher itself stays non-elevated. A UAC prompt is requested only when the Windows-level WSL command actually needs Administrator permission, and WSL updates are attempted as the normal user first. If a restart is required, the launcher offers to schedule it. After WSL is ready, the existing Ubuntu-24.04 automatic installation flow continues.

   The launcher then looks for Ubuntu 22.04 or newer by checking what each WSL distribution contains, so an Ubuntu registered under a custom name (for example with `wsl --import`) is found and reused instead of installing another one. If several are installed it uses, in order: the one you chose, `Ubuntu-24.04`, your default WSL distribution, then the newest. To choose one yourself, run `Windows_launch.bat --distro NAME` or set the `DL4ME_WSL_DISTRO` environment variable. Ubuntu-24.04 is only offered for installation when no Ubuntu (or only an Ubuntu older than 22.04) is installed; if a distribution cannot be checked, the launcher stops and names it rather than installing a second Ubuntu. See [Requirements installation](REQUIREMENTS_INSTALLATION.md) for details.

2. **Docker Desktop:**

   If Docker Desktop is already installed, both Docker's current per-user path and the traditional all-users path are detected automatically. If Docker Desktop is missing, DL4MicEverywhere offers to install it in Docker's supported **per-user** mode using the WSL 2 backend.

   - The per-user installation is stored under `%LOCALAPPDATA%\Programs\DockerDesktop`.
   - It does not require Windows Administrator privileges.
   - Before the download, DL4MicEverywhere displays Docker's Subscription Service Agreement and requires explicit consent.
   - The installer is downloaded from Docker's official HTTPS endpoint and its Windows Authenticode signature is checked before execution.
   - Windows containers are disabled because DL4MicEverywhere uses Linux containers only.

3. **Docker Desktop WSL integration and Ubuntu-user access:**

   Once Docker Desktop is running, DL4MicEverywhere first checks the selected Ubuntu distribution at the distribution level. It then verifies that the resolved non-root Ubuntu account can execute `docker info`, because that is the account used to run DL4MicEverywhere. If the Docker socket uses the standard `root:docker` group permissions and the Ubuntu account is not yet a member of that group, the launcher explains the privilege and asks for consent before adding the account to the Linux `docker` group. No Windows Administrator permission is required for this WSL-local change. If Docker Desktop has not enabled the distribution at all, the launcher instead provides the short manual **Settings > Resources > WSL Integration** instructions. DL4MicEverywhere does not modify Docker Desktop's settings file automatically and does not broaden Docker socket permissions.

4. **Ubuntu-side requirements:**

   After the Windows preflight succeeds, the Linux launcher installs only missing Ubuntu-side packages needed by DL4MicEverywhere (for example Tcl/Tk). It does not perform a full Ubuntu system upgrade. If those host packages require a restart, DL4MicEverywhere offers **Restart Now** or **Restart Later** and treats either choice as a normal completion state.

5. **The GUI opens and DL4MicEverywhere is ready to use.**

</details>

<details>
<summary>On Linux:</summary>

Run the following command in the terminal to create a double-click file:
> ℹ️ **NOTE**:
> You need to be located in the DL4MicEverywhere folder, where `.tools` folder is in.
```
bash .tools/create_desktop.sh
```
This will create a `DL4MicEverywhere.desktop` file in your Desktop. You will need to right-click the file and ´Allow Launching´, after that launch DL4MicEverywhere by double-clicking it. The automatic installation guides you through these steps:

1. **You need to enter the password when asked.** It is only needed the first time, to install missing system packages. Later launches, including building Docker images, do not ask for it.
2. **Tcl/Tk and Docker Engine are installed automatically if they are missing.** If an NVIDIA driver is present, the NVIDIA Container Toolkit is also installed so Docker can use the GPU. Your user is added to the `docker` group; log out and back in (or restart) when asked so this takes effect.
3. **The GUI will pop up, and you can start using DL4MicEverywhere**

> ℹ️ **Docker Engine instead of Docker Desktop on Linux**
> On Linux, DL4MicEverywhere uses Docker Engine, not Docker Desktop: Docker Desktop for Linux runs containers inside a virtual machine that cannot use NVIDIA GPUs. Compared with the Docker Desktop steps shown elsewhere in this guide:
> - There is no "start Docker Desktop" step: Docker Engine starts automatically with the computer.
> - Remove old images, and the Docker build cache left by image builds, with DL4MicEverywhere's own **File > Reclaim Docker Space...** menu option.
> - Container output is shown in the launcher terminal.
> - Docker Desktop's CPU/memory limits do not apply: Docker Engine can use the whole computer.
>
> **Existing Docker installations are never changed.** If Docker is already installed (for example on a shared server), DL4MicEverywhere uses it as it is. It does not reinstall it, change its configuration, or restart it. If something is missing (for example GPU support or your access to Docker), the launcher explains what to ask the computer's administrator for. You can install Docker Desktop for Linux yourself, but GPU acceleration is not available while it is the active Docker engine.

</details>


The [REQUIREMENTS INSTALLATION](REQUIREMENTS_INSTALLATION.md) page has detailed information about the requirements and instructions on how to manually install them. If you find problems with the installation, please, check our [Troubleshooting page](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/docs/TROUBLESHOOTING.md) and if your problem is not there, let us know creating an [issue](https://github.com/HenriquesLab/DL4MicEverywhere/issues).


# Quickstart 

**Launch the notebook selection GUI:**

Double-click the launcher in the DL4MicEverywhere folder that has the same name as your system (e.g., `Windows_launch` for Windows operating systems). A GUI will automatically pop-up.

**Select a notebook:**

- Select one of the available notebooks, such as U-Net 2D or StarDist 3D. This will populate the description on the right.

**Specify data and output folders:** 

- Use the GUI to select the folder containing your input data and the folder where you want to save results. 

**Click "Run" to launch the notebook:**

- This action will build a Docker container for the selected notebook and then start it. Follow the prompts to access the Jupyter interface through your web browser.

Now, you're ready to run deep learning workflows through an intuitive GUI!


# Step-by-step guide to use DL4MicEverywhere notebooks


## 1. Launch DL4MicEverywhere

Double-click the launcher in the DL4MicEverywhere folder that has the same name as your system (e.g., `Windows_launch` for Windows operating systems). A GUI will automatically pop-up.


<details>
<summary>On MacOs:</summary>


Double click the `MacOS_launch.command` file (you might get the [following message](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/docs/TROUBLESHOOTING.md#macos_launher-cannot-be-oppened)) or run the following command in the terminal:

> ℹ️ **NOTE**:
> You need to be located in the DL4MicEverywhere folder, where `MacOS_launch.command` is in.
```
bash MacOS_launch.command
```
</details>

<details>
<summary>On Windows:</summary>


Double click the `Windows_launch.bat` file (you might get the [following message](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/docs/TROUBLESHOOTING.md#windows_launher-cannot-be-oppened)) or run the following command in the terminal:

> ℹ️ **NOTE**:
> You need to be located in the DL4MicEverywhere folder, where `Windows_launch.bat` is in.
```
.\Windows_launch.bat
```
</details>


<details>
<summary>On Linux:</summary>

Right-click `Linux_launch.sh` file and select **Run as a Program**. 

Or double-click the `DL4MicEverywhere.desktop` file created in [Run DL4MicEverywhere for the first time](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/docs/USER_GUIDE.md#run-dl4miceverywhere-for-the-first-time).

Or run the following command in the terminal:

> ℹ️ **NOTE**:
> You need to be located in the DL4MicEverywhere folder, where `Linux_launch.sh` is in.
```
bash Linux_launch.sh
```
</details>

---

After using the appropriate launching option, a terminal window will open. This window will be in the background checking the requirements and executing the main code, please **DO NOT** close this window. Afterwards, if everything has gone well, the following GUI will appear: 

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_clean.png" 
     alt="Main window"
     width="40%" 
     height="40%" />
     
DL4MicEverywhere can also be launched, without GUI, via the command line, check out our [CLI User Guide](docs/CLI_USER_GUIDE.md) for how to do it.

## 2. GUI interface

The image below displays the basic GUI interface. A default list of model notebooks is provided. First, you need to choose the folder containing the model you want to use:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_notebook_type.png" 
     alt="Notebook type"
     width="30%" 
     height="30%" />

The available folders are: 
 - [Bespoke_notebooks](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/notebooks/Bespoke_notebooks/README.md)
 - [External_notebooks](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/notebooks/External_notebooks/README.md)
 - [ZeroCostDL4Mic_notebooks](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/notebooks/ZeroCostDL4Mic_notebooks/README.md)

After selecting the folder, you need to choose the notebook you want to use from the second list:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_notebook_name.png" 
     alt="Main window"
     width="30%" 
     height="30%" />

After selecting the notebook, there are only two mandatory arguments: **Data folder** and **Output folder**. 

### Choose the data folder

In the **Path to the data folder** section, you can either paste the path to the file directly or click on the **Select** button. 

> ℹ️ **NOTE**:
> If you are on Windows, plese use the **Select** button instead of pasting the path. The GUI is run inside the Windows Subsystem for Linux, that changes the path's format. For example `C:\Users\username\Downloads` will need to be `/mnt/c/Users/username/Downloads`. 

The path you select here should lead to the folder containing the data you want to use in your model, such as the images for training, the weights of a pretrained model, etc. Clicking the **Select** button will open a window displaying your file system:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/DATA.png" 
     alt="Window to choose the data folder"
     width="60%" 
     height="60%" />

After selecting the path to the folder, the main window should look like this:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_data.png" 
     alt="Main window after data folder"
     width="40%" 
     height="40%" />


### Choose the output folder

In the **Path to the output folder** section, you can either paste the path to the file directly or click on the **Select** button. 

> ℹ️ **NOTE**:
> If you are on Windows, plese use the **Select** button instead of pasting the path. The GUI is run inside the Windows Subsystem for Linux, that changes the path's format. For example `C:\Users\username\Downloads` will need to be `/mnt/c/Users/username/Downloads`.

> ⚠️: **IMPORTANT:**
> Only the files you store in this folder will be saved once you close the program, the rest will be lost.

The path you select here should lead to the folder where you plan to save and store the results of the notebook. Clicking the **Select** button will open a window displaying your file system:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/OUTPUT.png" 
     alt="Window to choose the output folder"
     width="60%" 
     height="60%" />

After selecting the path to the folder, the main window should look like this:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_output.png" 
     alt="Main window after output folder"
     width="40%" 
     height="40%" />

With these arguments set, you can click **Run** to execute the program. Additionally, you can choose to use a GPU (if your device has one) and you can assign a custom tag to the **Docker image** that will be built.

### Activate/Deactivate the GPU

> ℹ️ **NOTE**:
> This option, will only be available if a configured Nvidia Graphic Card is detected on your computer.

The **Allow GPU** checkbox allows you to choose whether or not to use the GPU (it is unchecked by default). To use the GPU you just need to click it and a ☑️ will appear.

### Load previous setting

The first time you run DL4MicEverywhere this setting will be disabled, as there are no previous settings. Once you click `Run`, the used settings will be stored and will be available in the next time you run DL4MicEverywhere. By clicking this button you will load the last settings that were used, facilitating the workflow in cases where you are running the same configuration multiple times. 

## 3. Docker images

DL4MicEverywhere will either get a **Docker image** from Docker Hub or build one for you if there isn't one suitable for your operating system and configuration. The GUI may ask you:

1. If there is already a **Docker image** on your computer, would you like to rebuild and replace it?
    - Yes: You want to create a new **Docker image** instead of using the one in your computer.
    - No: You want to use the existing **Docker image** on your computer.
3. If there is no **Docker image** on your computer but there is one on Docker Hub, would you like to download it?
    - Yes: You want to download the **Docker image** from Docker Hub.
    - No: You want to create the **Docker image** on your computer.

> ℹ️ **NOTE**:
> Your system might require root access or password authentication to build a **Docker image**.
<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/PASSWORD_BUILDIMAGE.png" 
     alt="Root access is required to build a docker image"
     width="40%" 
     height="40%" />
   
While building or pulling the **Docker image**, your terminal window will look like this:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/IMAGE_BUILD_TERMINAL.png" 
     alt="Terminal after building a docker image"
     width="60%" 
     height="60%" />

**Docker images** occupy some memory, so it is advisable to manage them periodically. Check how to do it [here](DOCKER_DESKTOP.md)

### Why an image may not be available for your computer

Each notebook has separate images for Intel/AMD computers (AMD64), for ARM computers such as Apple Silicon Macs (ARM64), and for NVIDIA GPUs (Intel/AMD only). Each image is tested on its own, and only the ones that pass are published. If the ARM64 image fails, for example, the Intel/AMD image is still published, so that the people who can use it do not have to wait. The [image status report](../.tools/test-notebooks.md) shows which images passed.

If neither Docker Hub nor your computer has an image you can use, DL4MicEverywhere builds the current version on your computer without asking. If the image is missing because one of its packages does not work on your type of computer, this build can fail too. You can then:

- select an older version in the **Version** list, if there is one. It may have an image for your computer;
- run the notebook without the GPU, if only the GPU image is missing;
- use a computer of the other type, or wait for a new version of the notebook.

A few notebooks are only made for Intel/AMD computers. On an ARM computer, DL4MicEverywhere stops with a message that says so.

### Image checks before the notebook opens

DL4MicEverywhere checks every image before it opens the notebook, also when the image was downloaded or was already on your computer. If the image of the current version fails a check, the notebook does not open, and the terminal shows what failed. For older versions, see [Using older Docker image versions](#using-older-docker-image-versions).

## 4. Working with DL4MicEverywhere notebooks
After building a **Docker image** and running a container to run the notebooks, DL4MicEverywhere will automatically run Jupyter Lab and open it in the default browser.
The notebooks, inspired by ZeroCostDL4Mic, are designed to be user-friendly and do not require programming skills to run them. Follow their [Step-by-step "How to"](https://github.com/HenriquesLab/ZeroCostDL4Mic/wiki/Step-by-step-run-through) to get further details about parameters and data formats. 

When you open the notebook in Jupyter Lab, code cells are hidden with three dots `...`. 

When you run the code cells (either by pressing `Ctrl+Enter` or clicking on the play symbol on the top bar of the notebook), an interactive menu appears as shown in the image. In this menu, you can specify any required parameter. After specifying all the parameters, click on "Load and run". Note that if you do not click, the code of that cell will not run. Likewise, if you run the cell again, the parameters will need to be specified again. 

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/NOTEBOOK_PARAMS.png" 
     alt="Notebook parameters"
     width="100%" 
     height="100%" />

**IMPORTANT**: 
- Docker is running on a virtual machine, so the main path is `/home/` and anything shown on the left directory, is placed inside `/home/`. This means that when we want to provide the path to `data` in the code, we need to indicate it as `"/home/data"`.
- Anything stored outside of the `Data` and `Results` folder will disappear when stopping the docker container or closing the terminal. Thus, anything you want to save, including the notebook, needs to be placed in the Results folder. 

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/JUPYTERLAB_DIR.png" 
     alt="Jupyter Lab home directory"
     width="60%" 
     height="60%" />

## 5 Containerise your own pipelines (Advanced options)
The advance options of DL4MicEverywhere allows for the containerisation of local pipelines or custom configurations that are not published as part of the collection of DL4MicEverywhere. It also provides a chance to test the containerisation and the format of DL4MicEverywhere notebooks before uploading them . 

Clicking on the **Advanced options** button at the bottom will display a new section:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_advanced.png" 
     alt="Advanced options"
     width="40%" 
     height="40%" />

When you choose this option, the **default notebooks** section will be disabled and will not consider the information you provide there. The rest of the arguments you provided will remain intact. In the advanced options, you can provide paths to local files of the `configuration.yaml`, `notebook.ipynb`, and a dependency input such as `requirements.txt`.

### Select a local `configuration.yaml`:

In the **Path to the configuration.yaml** section, you can either paste the path to the file directly or click on the **Select** button. 

Providing a valid `configuration.yaml` file is **mandatory** when using the advanced options. You need to select the path to the configuration.yaml file you want to use (make sure it follows the [defined structure](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/docs/FORMAT.md)). Clicking the **Select** button will open a window displaying your file system:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_config_select.png" 
     alt="Select the local configuration"
     width="60%" 
     height="60%" />

After selecting the file, the window should look like this:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_config.png" 
     alt="Select the local configuration result"
     width="40%" 
     height="40%" />

### Select a local notebook:

Just like the `configuration.yaml` file selection, you can select a `.ipynb` notebook instead of the one provided in the `configuration.yaml` that follows the ZeroCostDL4Mic structure:


<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_notebook_select.png" 
     alt="Select the local notebook"
     width="60%" 
     height="60%" />

After selecting the file, the window should look like this:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_notebook.png" 
     alt="Select the local notebook result"
     width="40%" 
     height="40%" />

### Select a local requirements file:

You can also select a local dependency input instead of the one provided in `configuration.yaml`. Use `requirements.txt` as the human-edited dependency file. List the direct Python dependencies and constraints you want; DL4MicEverywhere automatically generates or reuses a sibling `requirements.lock.txt` and installs the lock rather than the input directly:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_requ_select.png" 
     alt="Select the local requirements"
     width="60%" 
     height="60%" />

After selecting the file, the window should look like this:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_requ.png" 
     alt="Select the local requirements result"
     width="40%" 
     height="40%" />

### Assign a custom tag to the **Docker image**

You can enter the tag you want in the **Tag** textbox. In the following example, we assign the tag 'MyTag' to the **Docker image**:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/GUI_USER_GUIDE/gui_tag.png" 
     alt="Main window after Tag"
     width="40%" 
     height="40%" />
 

### Using older Docker image versions

When a specific older version is selected from the **Version** list, DL4MicEverywhere treats that version as a published artifact. It will never rebuild an older tag from the current `configuration.yaml`.

- If the exact image already exists locally, you can **Use Existing Image**, **Download from Docker Hub** to refresh/replace it, or **Cancel**.
- If the image is not local, the only available action is **Download from Docker Hub** (or **Cancel**).
- If Docker Hub does not provide that historical image for the current architecture, DL4MicEverywhere reports that the selected version is unavailable instead of attempting a local build.
- If the image fails the check of its Python packages, DL4MicEverywhere tells you and asks whether to launch it anyway. The notebook may still work, but its environment has not been validated, and `docker_info.txt` in your output folder records the session as `NOT VALIDATED`. If any other check fails, the notebook does not open.

The normal **Build Locally** option remains available only for the current/default notebook version.
