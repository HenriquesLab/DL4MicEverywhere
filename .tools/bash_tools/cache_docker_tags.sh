#!/bin/bash

# Write the published versions of every notebook to .tools/.cache/.cache_versioning.
# The GUI's list of older versions is read from that file.

# Get the basedir
SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || exit 1
source "$SCRIPT_DIR/path_utils.sh" || exit 1
BASEDIR=$(dl4me_realpath "$SCRIPT_DIR") || exit 1

# Import safe YAML value loader
source "$BASEDIR/get_yaml_args.sh"

tags_url="https://hub.docker.com/v2/repositories/henriqueslab/dl4miceverywhere/tags"
# Seconds to wait before downloading the tags again. Docker Hub's request limit
# is reset within a minute.
retry_delay="${DL4ME_TAGS_RETRY_DELAY:-60}"

# <notebook>-z<notebook version>-d<DL4MicEverywhere version>, without the suffix
# of the GPU, candidate or single-architecture images. Some notebook versions
# have two numbers, like 1.12.
release_pattern='^[zbe]([0-9]+(\.[0-9]+)+)-d[0-9]+\.[0-9]+\.[0-9]+$'

# Every tag of the repository, one per line, the most recently updated first
all_tags=""

# Download all the tags once. Docker Hub limits the number of requests, so they
# cannot be downloaded again for each notebook. Fails if any tag is missing.
function download_tags {
    local page=1
    local page_tags expected received

    all_tags=""
    while true; do
        if ! curl -fsSL --max-time 60 -o "$response_file" "$tags_url?page_size=100&page=$page"; then
            echo "Could not download page $page of the Docker Hub tags." >&2
            return 1
        fi

        page_tags=$(grep -o '"name": *"[^"]*' "$response_file" | sed 's/.*"//')
        if [ -z "$page_tags" ]; then
            echo "Page $page of the Docker Hub tags has no tags." >&2
            return 1
        fi
        all_tags="${all_tags}${page_tags}"$'\n'

        # The last page has no next page
        if grep -q '"next": *null' "$response_file"; then
            break
        fi
        page=$((page + 1))
    done

    # A tag published during the download moves the others to the next page, so
    # one of them can appear twice.
    all_tags=$(printf '%s' "$all_tags" | awk '!seen[$0]++')

    expected=$(grep -o '"count": *[0-9]*' "$response_file" | head -n 1 | sed 's/.*[^0-9]//')
    received=$(printf '%s\n' "$all_tags" | wc -l | tr -d '[:space:]')
    # More tags than the count is not a problem: for some minutes after a tag is
    # published, Docker Hub lists it but does not count it yet.
    if [ -z "$expected" ] || [ "$received" -lt "$expected" ]; then
        echo "Docker Hub has ${expected:-an unknown number of} tags, but $received were downloaded." >&2
        return 1
    fi
}

function save_versioning {
    local notebook_name="$1"

    local list_versions=""
    local list_tag=""
    local paired_version_tag=""

    local tag suffix version
    while IFS= read -r tag; do
        # Only the released images of this notebook
        suffix="${tag#"$notebook_name"-}"
        [ "$suffix" != "$tag" ] || continue
        [[ "$suffix" =~ $release_pattern ]] || continue
        version="${BASH_REMATCH[1]}"

        # The same notebook version can be available for different
        # DL4MicEverywhere versions. The first tag found is the latest one.
        # The whole version is compared, because 1.1 is also part of 1.12.
        case " $list_versions " in
            *" $version "*|*" $version(latest) "*) continue ;;
        esac

        # The first version is marked as the latest
        if [ -z "$list_versions" ]; then
            list_versions="${version}(latest)"
            list_tag="${tag}"
        else
            list_versions="${list_versions} ${version}"
            list_tag="${list_tag} ${tag}"
        fi

        # Bash variables cannot have dots, that is why they are replaced with '_'
        paired_version_tag="${paired_version_tag}"$'\t'"${version//./_}: ${tag}"$'\n'
    done <<< "$all_tags"

    printf "\tversion_list: '%s'\n" "$list_versions" >> "$new_cache_file"
    printf "\ttag_list: '%s'\n" "$list_tag" >> "$new_cache_file"
    printf '%s\n' "$paired_version_tag" >> "$new_cache_file"

    echo "$notebook_name: ${list_versions:-no published version}"
}

cache_file="$BASEDIR/../.cache/.cache_versioning"
mkdir -p "$BASEDIR/../.cache/" || exit 1

# The current file is only replaced once the new one is complete
new_cache_file=$(mktemp) || exit 1
response_file=$(mktemp) || exit 1
trap 'rm -f "$new_cache_file" "$response_file"' EXIT

echo "Downloading the tags of the Docker images."
attempt=1
until download_tags; do
    if [ "$attempt" -ge 3 ]; then
        echo "The version lists were not updated." >&2
        exit 1
    fi
    attempt=$((attempt + 1))
    echo "Trying again in $retry_delay seconds." >&2
    sleep "$retry_delay"
done

echo "Storing the possible versions of each Docker image."
echo "" > "$new_cache_file"

# Iterate through notebook types
for notebook_type in "$BASEDIR"/../../notebooks/*; do
    # Iterate through each notebook
    for notebook_folder in "$notebook_type"/*; do
        if [ -d "$notebook_folder" ]; then
            # Extract the notebook url from the configuration file
            load_yaml_args_from_file "$notebook_folder/configuration.yaml" || continue
            notebook_url="$config_dl4miceverywhere_notebook_url"

            # Get the notebook name (which is related to the docker image tag)
            notebook_name=$(basename "$notebook_url")
            notebook_name=${notebook_name%".ipynb"}
            notebook_name=$(echo "$notebook_name" | tr '[:upper:]' '[:lower:]')

            fixed_notebook_folder="$(echo "$notebook_folder" | tr . _ | tr - _)"

            echo "$(basename "$fixed_notebook_folder"):" >> "$new_cache_file"

            save_versioning "$notebook_name"
        fi
    done
done

# Not moved: the file keeps its permissions, which mktemp would restrict.
cat "$new_cache_file" > "$cache_file" || exit 1
