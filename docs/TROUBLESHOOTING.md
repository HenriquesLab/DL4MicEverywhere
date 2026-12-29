# Troubleshooting Guide

This guide provides solutions to common issues encountered when using DL4MicEverywhere.

## Docker Issues

### **Docker daemon fails to start**

- Ensure your OS meets the requirements for Docker Desktop. Check Docker Desktop's current system requirements for your Windows or macOS release; Docker supports a rolling set of operating-system versions.
- On Linux, ensure Docker engine is installed and the service is running. Check status with: `systemctl status docker`
- Confirm your user is in the `docker` group to avoid permission errors.

### **"Docker is running, but your user is not allowed to use it" (Linux)**

Docker answered with `permission denied` on its socket: your user is not (yet) in the `docker` group. If DL4MicEverywhere has just installed Docker, log out and back in (or restart). Otherwise ask the computer's administrator to run `sudo usermod -aG docker <your user>`. DL4MicEverywhere does not use `sudo` to work around this, because images built with `sudo` end up where later `docker run` commands cannot find them.

### **Cannot pull Docker images** 

- Verify internet connection and proxy settings. Docker needs access to Docker Hub.
- If authentication errors occur, re-enter Docker Hub credentials in Docker Desktop settings or `~/.docker/config.json`.
- For GitHub Package Registry images, ensure you are logged in with: `docker login docker.pkg.github.com`

### **Docker command not found**

- Ensure Docker CLI client is installed and in your PATH. 
- On Linux, you may need to add user to `docker` group. Log out and back in for changes to take effect.

### **Docker takes too long to start**

- Increase Docker resources in Preferences > Resources. At least 2 CPUs and 4GB memory recommended.
- On Linux, check other processes consuming resources. Docker may need more RAM/CPUs.

### **Docker Desktop does not become ready after DL4MicEverywhere opens it on Mac**

- Open Docker Desktop from `/Applications/Docker.app` and complete any first-run onboarding or license dialog.
- Wait until Docker Desktop reports that the engine is running, then launch DL4MicEverywhere again.
- If Docker Desktop reports that the application is damaged or cannot start, reinstall it using Docker's current macOS installation guide rather than force-killing internal Docker processes.
- DL4MicEverywhere waits up to two minutes for `docker info` to become responsive and reports a prerequisite error if the engine is still unavailable.

### **DL4MicEverywhere builds the image instead of downloading it**

- Check your internet connection. DL4MicEverywhere also builds the image when it cannot reach Docker Hub.
- Docker Hub may have no image of the current version for your type of computer (Intel/AMD or ARM), or for the GPU, because that image did not pass its tests. See [why an image may not be available for your computer](USER_GUIDE.md#why-an-image-may-not-be-available-for-your-computer).

### **"The Docker image did not pass validation" or "The Docker image failed its post-build checks"**

DL4MicEverywhere checks every image before it opens the notebook, and this one failed. The terminal shows which check failed.

- If the image was already on your computer, download it again or rebuild it.
- If you enabled the GPU and the message is about the GPU, see [GPU check failed: which layer?](#gpu-check-failed-which-layer)
- Otherwise, [raise an issue](https://github.com/HenriquesLab/DL4MicEverywhere/issues) with the output of the terminal. In the meantime, an older version from the **Version** list may work.

### **Docker cannot build image**
- Your docker client might be out of space. [Read here how to clear space](https://github.com/HenriquesLab/DL4MicEverywhere/blob/main/docs/DOCKER_DESKTOP.md).


### **Docker Desktop - Windows Hypervisor is not present**

This issue happens on Windows computers because the virtualization is not enabled in you BIOS and usually comes with the following message and forcing Docker to stop or close.

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/TROUBLESHOOTING/Windows_virt_docker.PNG" 
     alt="Docker virtualization"
     width="60%" 
     height="60%" />

This process requires you to restart your computer, enter the BIOS and enabling this option. For more detailed instructions, we recommend following the step described on the following videos [Enable Virtualization on Windows 10](https://www.youtube.com/watch?v=LQIyowZMiY8) or [Enable Virtualization on Windows 11](https://youtu.be/t8f-zw_wcWM?si=pG2FlhXMImwrWfg7).

### **Windows Firewall asks whether Docker Desktop Backend may access public and private networks**

Choose **Cancel** (do not allow). DL4MicEverywhere opens the notebook through `localhost`, which Windows Firewall does not block, so the notebook keeps working. Allowing access would only let other computers on your network reach the Jupyter session, and it needs administrator rights.

Current DL4MicEverywhere versions publish the notebook port on `127.0.0.1` only, so this prompt should no longer appear because of DL4MicEverywhere. If it still does, another container or application is publishing a port on all network interfaces.

## GPU Support

### **GPU check failed: which layer?**

After an image is ready, DL4MicEverywhere checks GPU access in three layers and names the one that failed:

1. **Docker -> GPU passthrough.** Docker cannot give containers the GPU at all (`could not select device driver "" with capabilities: [[gpu]]`).
   - *Linux with Docker Engine:* the NVIDIA Container Toolkit is missing. See [GPU support](REQUIREMENTS_INSTALLATION.md) or run `bash .tools/bash_tools/requirements_installation/nvidia_container_toolkit.sh --print-instructions`.
   - *Linux with Docker Desktop:* Docker Desktop for Linux cannot use NVIDIA GPUs. Use Docker Engine (`docker context use default` if it is installed).
   - *Windows:* update Docker Desktop (*Check for updates*) and the Windows NVIDIA driver; do not install a driver inside Ubuntu.
   - *All:* `nvidia-smi` must work on the computer itself.
2. **CUDA/cuDNN libraries in the image.** Docker reaches the GPU, but the CUDA/cuDNN versions in the image do not match what TensorFlow was built for, or are newer than the host driver supports. The report shows both versions. Update `cuda_version`/`cudnn_version` in the notebook's `configuration.yaml`, or update the NVIDIA driver.
3. **Framework.** Docker and the libraries look fine, but TensorFlow or PyTorch still cannot use the GPU. The framework's own error is shown.

GPU images install exactly the cuDNN version in `configuration.yaml` (`cudnn_version`); cuDNN 8 and cuDNN 9 (`libcudnn9-cuda-<major>`) are both supported.

### **Notebooks fail with CUDA errors**

- Verify Nvidia drivers are properly installed for your GPU.
- Ensure the NVIDIA Container Toolkit is installed and configured for Docker (Linux).
- Consider updating Nvidia driver and CUDA to latest compatible versions.
- Ensure that you have checked `Enable GPU-backend inference`:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/TROUBLESHOOTING/DockerDesktop_GPU_Enable.png" 
     alt="Docker Desktop Enable GPU backed"
     width="50%" 
     height="50%" />
     
### **Docker fails to detect GPU** 

- Check `nvidia-smi` works outside Docker. If not, reinstall Nvidia driver.
- Ensure no other processes (e.g. X server) are using GPU when starting Docker.

### **Out of memory on GPU**

- Lower batch size or model complexity to reduce VRAM usage.
- Consider using a GPU with more VRAM.
- Enable paging to swap some GPU memory to system RAM.

## Notebooks 

### **Notebooks fail to build**

- Check Docker build logs for errors. Debug or raise issue.
- Consider updating Docker engine and Nvidia driver to latest versions.

### **Notebooks fail to open right after building Docker image in Windows**

- Run the **Windows_launcher.bat** again.
- Click `Load previous settings` and then `Run`.

### **Terminal command of DL4MicEverywhere does not find the specified files**

- Ensure that all the paths are given with "quotation marks" and remove spaces in the file names. 
- Verify that the paths to the files are correct.

### **Mounted data and results folder in Jupyter lab are empty**

- Review the permissions to the folders you specified. If they are protected, DL4MicEverywhere will not be able to mount them. The first time launching DL4MicEverywhere, Docker will ask for permission to access the folder. Please, click on Yes.
- Security and privacy permissions to the folders in iOS (Mac) can be set up in Files and Folders as shown in the images: System Settings > Privacy & Security > Files and Folders > Docker > Activate the needed folders. (Note that all the content in DL4MicEverywhere is open-source, so you can check all the steps taken in the docker image build and also in the notebooks).
- <img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/SECURITY_PRIVACY_MAC.png" 
     alt="Security and Permissions Mac"
     width="50%" 
     height="50%" /> <img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/SECURITY_FOLDERS_MAC.png" 
     alt="Security and Permissions Mac"
     width="50%" 
     height="50%" />

### **Issues loading the data and errors with imagecodecs**

- Some .tiff files can be compressed and need `imagecodecs` python package to be installed. This package cannot be installed at the moment in iOS (Mac) systems. To fix this, the images need to be restored without compression.
  For this, you can either open and restore them without compression using `tifffile` in Python or you can use Fiji/ImageJ. Here is a quick ImageJ macro code to do it automatically:
  ```
  //-------------------------------------------------------------------------
  //  PATH: the path containing a folder with the images you want to open and save again as tif files.
  //  input_folder: the name of the folder containing the images. If it has a different name, please change it.
  //  new_folder_seg: the name of the new folder created to save the images again.
  //-------------------------------------------------------------------------

  PATH = "/Users/esti/Documents/DL4MicEverywhere/data/";
  input_folder = "images/";
  new_folder_seg = "uncompressed_images/";
  
  files = getFileList(PATH + input_folder);
  print(files.length+" images in the directory " + PATH);
  
  if (!File.exists(PATH + new_folder_seg)){
    	File.makeDirectory(PATH + new_folder_seg);
    	if (!File.exists(PATH + new_folder_seg)){
    		exit("Unable to create a directory for masks. Check User permissions.");
    	}
    }
  // Process each image with the trained model and save the results.
  for (i=0; i<files.length; i++) {
  	// avoid any subfolder
  	if (endsWith(files[i], ".tif")){
  		
  		// store the name of the image to save the results
  		image_name = File.getNameWithoutExtension(PATH + input_folder + files[i]);
  
  		// open the image
  		open(PATH + input_folder + files[i]);		
  		
  		// save
  		selectWindow("Result of " + files[i]);
  		saveAs("Tiff", PATH + new_folder_seg+image_name+".tif");
  		run("Close All");
  	}
  }
  ``` 

### **Kernel crash/fail or notebooks run slow**

**Option 1**: Increase `CPU limit`, `Memory limit` and `Swap` on Docker Desktop settings.

> If you are on Windows you will need to follow [this different steps](https://learn.microsoft.com/en-us/windows/wsl/wsl-config#configure-global-options-with-wslconfig).

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/DockerDesktop_Settings.png" 
     alt="Docker Desktop settings"
     width="70%" 
     height="70%" />

**Option 2**: Lower model and data complexity. Simplify notebooks.

**Option 3**: Consider using a machine with more powerful CPU/GPU resources.

### **Notebooks crash/fail**

- Check notebook logs for errors and debug. 
- Raise issue with logs and steps to reproduce problem.

### **Models produce poor results**

- Ensure training data is sufficient and correctly formatted.
- Try tuning model hyperparameters and architecture.
- Consider using a more suitable model or training scheme.
 
## Launchers

### **`MacOs_launcher` cannot be oppened**

> ℹ️ **macOS 15 (Sequoia) and later:** the right-click > **Open** shortcut shown below no longer bypasses this warning. Instead, click **Done**, open **System Settings > Privacy & Security**, and click **Open Anyway** next to the `MacOS_launch.command` message (once). Alternatively run `xattr -dr com.apple.quarantine /path/to/DL4MicEverywhere` in Terminal. Copies downloaded with `git clone` are not affected.

### **The GUI crashes on macOS with "Launch Constraint Violation" (Tk 8.5)**

macOS 15 refuses to start the outdated Tcl/Tk 8.5 bundled with the system (`/usr/bin/wish`). The launcher installs and uses Homebrew's `tcl-tk` instead. If you still see this error, run `brew install tcl-tk` and launch DL4MicEverywhere again.

MacOS computers will notify you that the file you want to launch cannot verified if it is free from malware and it will pop you the following message:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/TROUBLESHOOTING/macos_cannot_open.png" 
     alt="Cannot open"
     width="30%" 
     height="30%" />

In that case, instead of double-clicking the file you will need to tight click it and chose the `Open` option as in the following image:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/TROUBLESHOOTING/macos_right_click.png" 
     alt="Right click"
     width="40%" 
     height="40%" />

This time you will get a different message, and by clicking `Open` you are allowing your to run by double click the launcher for future occasions. 
     
<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/TROUBLESHOOTING/macos_allows_open.png" 
     alt="Allow open"
     width="30%" 
     height="30%" />

### **`Windows_launher` cannot be oppened**

Please ensure you have downloaded DL4MicEverywhere as a ZIP file from the DL4MicEverywhere repository. The Git clone will not work, as Windows auto-converts the files.

Windows computers will warn you that the file you want to launch is an unrecognized app and will pop you the following message:

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/TROUBLESHOOTING/Windows_cannot_open.png" 
     alt="Windows cannot open"
     width="30%" 
     height="30%" />
     
To allow the double click launching you just need to choose the ´More info´ option and after that click on ´Run anyway´ as in it can be seen below, allowing with this to run this file in future occasions.


<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/TROUBLESHOOTING/Windows_allow_open.png" 
     alt="Windows allow"
     width="30%" 
     height="30%" />
     
## General

### **WsRegisterDistribution failed with error: 0x80370102**

This issue happens on Windows computers because the virtualization is not enabled in you BIOS and usually comes with the following message and forcing Docker to stop or close.

<img src="https://github.com/HenriquesLab/DL4MicEverywhere/blob/documentation/Wiki%20images/TROUBLESHOOTING/Windows_virt_wsl.PNG" 
     alt="WSL virtualization"
     width="75%" 
     height="75%" />

This process requires you to restart your computer, enter the BIOS and enabling this option. For more detailed instructions, we recommend following the step described on the following videos [Enable Virtualization on Windows 10](https://www.youtube.com/watch?v=LQIyowZMiY8) or [Enable Virtualization on Windows 11](https://youtu.be/t8f-zw_wcWM?si=pG2FlhXMImwrWfg7).

---

Still encountering problems? Search GitHub issues or raise a new one with details to reproduce the problem. We'll do our best to help resolve it!
