#!/bin/bash
set -eu
umask 077

if [ "${1:-}" = "--help" ]; then
    echo "Usage: bash start_maskview.sh"
    echo "Interactively submit a bounded MaskView session through ION."
    exit 0
fi
if [ "$#" -ne 0 ]; then
    echo "Usage: bash start_maskview.sh" >&2
    exit 2
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
default_layout=/nfs/pdx/disks/mpe_fib_003/Avalon_DB/TSMC_2nm/novaLake_CPU_8P_16E_Ext_r0_v0
project_parent="$(dirname "$(dirname "$script_dir")")"
default_collateral="$project_parent/NVLS28C_N2P_L2P_db/L2P_generation/input_collaterals"
if [ ! -d "$default_collateral" ] && [ -d "$project_parent/L2P_generation/input_collaterals" ]; then
    default_collateral="$project_parent/L2P_generation/input_collaterals"
fi
default_setup=/p/hdk/cad/Synopsys_CadNav/latest_Avalon/Avalon.cshrc
default_groups='intelall soc soc73 n7 n7fe n6 gdlusers db_p1276p db_tsmc5 db_tsmc7nm db_p1278p db_tsmc2nm fibgroup'

echo 'Current collateral scope: NVL S28C C-die only; other die collateral is not yet configured.'
echo 'Default flavor: NVL S28C CPU 816 die, TSMC 2nm; MBIST and PBIST L2P collateral.'
echo "Default layout: $default_layout"
echo 'The tested launch uses an Oregon/PDX ION session; query/extract are separate steps.'
read -r -p 'Use the NVL S28C CPU 816 default flavor? [Y/n] ' answer
case "$answer" in
    ''|[yY]|[yY][eE][sS]) flavor='NVL S28C CPU 816'; default_flavor=1 ;;
    [nN]|[nN][oO])
        read -r -p 'Flavor name: ' flavor
        [ -n "$flavor" ] || { echo 'A flavor name is required.' >&2; exit 2; }
        default_flavor=0 ;;
    *) echo 'Answer yes or no.' >&2; exit 2 ;;
esac

if [ "$default_flavor" -eq 1 ]; then
    read -r -p "MaskView layout path [$default_layout]: " layout
    layout="${layout:-$default_layout}"
else
    read -r -p 'MaskView layout path for this flavor: ' layout
fi
case "$layout" in /*) ;; *) echo 'An absolute layout path is required.' >&2; exit 2 ;; esac

read -r -p 'Bitmap domain (CCF, Core, Uncore, or Atom CMA): ' domain
case "$domain" in
    [cC][cC][fF]) domain=ccf ;;
    [cC][oO][rR][eE]) domain=core ;;
    [uU][nN][cC][oO][rR][eE]) domain=uncore ;;
    [aA][tT][oO][mM]\ [cC][mM][aA]|[aA][tT][oO][mM]-[cC][mM][aA]|[cC][mM][aA]) domain=cma ;;
    *) echo 'Choose CCF, Core, Uncore, or Atom CMA. Atom RF uses the array-IP flow and does not launch MaskView.' >&2; exit 2 ;;
esac
[[ -n "${domain//[[:space:]]/}" ]] || { echo 'A domain is required.' >&2; exit 2; }
read -r -p 'Bitmap/EBB name(s) to process (space-separated, explicit names only): ' bitmaps
[[ -n "${bitmaps//[[:space:]]/}" ]] || { echo 'At least one bitmap/EBB name is required.' >&2; exit 2; }
read -r -a bitmap_names <<< "$bitmaps"
for bitmap_name in "${bitmap_names[@]}"; do
    case "$bitmap_name" in
        [aA][lL][lL]) echo 'Select explicit bitmap/EBB names; all is not accepted.' >&2; exit 2 ;;
    esac
done

if [ "$default_flavor" -eq 1 ]; then
    read -r -p 'ION site: PDX/Oregon, QRRA/Ronler Acres, or PG/Penang [PDX]: ' site_choice
    site_choice="${site_choice:-PDX}"
else
    read -r -p 'ION site: PDX/Oregon, QRRA/Ronler Acres, or PG/Penang: ' site_choice
fi
case "$site_choice" in
    [pP][dD][xX]|[oO][rR]) site=pdx; site_label='Oregon/PDX' ;;
    [qQ][rR][rR][aA]|[rR][aA]) site=ra; site_label='QRRA/Ronler Acres' ;;
    [pP][gG]|[pP][nN][gG]) site=png; site_label=Penang ;;
    *) echo 'Select PDX, QRRA, or PG.' >&2; exit 2 ;;
esac

read -r -p 'ION compute host short name (leave blank for scheduler selection): ' compute_host
if [ -n "$compute_host" ] && [[ ! "$compute_host" =~ ^[A-Za-z0-9][A-Za-z0-9-]*$ ]]; then
    echo 'Use a short compute host name containing only letters, numbers, and hyphens.' >&2
    exit 2
fi

read -r -p "Collateral root [$default_collateral]: " collateral_root
collateral_root="${collateral_root:-$default_collateral}"
collateral_changes='NVL S28C CPU collateral'
if [ "$default_flavor" -eq 0 ]; then
    read -r -p 'Are any collaterals different from NVL S28C CPU? [Y/n] ' answer
    case "$answer" in
        ''|[yY]|[yY][eE][sS])
            read -r -p 'Changed collateral paths (bitmap, L2R, DFT/RAM, PBIST UDL, etc.): ' collateral_changes
            [ -n "$collateral_changes" ] || { echo 'Specify the changed collateral paths.' >&2; exit 2; } ;;
        [nN]|[nN][oO]) collateral_changes='User confirmed reuse of NVL S28C CPU collateral' ;;
        *) echo 'Answer yes or no.' >&2; exit 2 ;;
    esac
fi

if [ "$site" = pdx ]; then
    read -r -p 'ION group [/MFG/all/general]: ' ion_group
    ion_group="${ion_group:-/MFG/all/general}"
    read -r -p "Avalon setup file [$default_setup]: " avalon_source
    avalon_source="${avalon_source:-$default_setup}"
    read -r -p "wash groups [$default_groups]: " group_input
    group_input="${group_input:-$default_groups}"
else
    read -r -p 'ION group for this site: ' ion_group
    read -r -p 'Avalon setup file for this site: ' avalon_source
    read -r -p 'wash groups for this site (space-separated): ' group_input
fi
[ -n "$ion_group" ] && [ -n "$avalon_source" ] && [ -n "$group_input" ] || {
    echo 'ION group, Avalon setup file, and wash groups are required.' >&2; exit 2;
}
read -r -a wash_groups <<< "$group_input"
read -r -p 'New session directory on shared storage (absolute path): ' session_dir
case "$session_dir" in /*) ;; *) echo 'An absolute session path is required.' >&2; exit 2 ;; esac
[ ! -e "$session_dir" ] && [ ! -e "$session_dir.inputs" ] || {
    echo 'Session directory or inputs file already exists.' >&2; exit 1;
}
read -r -p 'Maximum session duration in seconds [3600]: ' duration
duration="${duration:-3600}"
[[ "$duration" =~ ^[1-9][0-9]*$ ]] || { echo 'Duration must be a positive integer.' >&2; exit 2; }

printf '\nFlavor: %s\nSite: %s (%s)\nHost: %s\nLayout: %s\nDomain: %s\nBitmaps/EBBs: %s\nCollateral root: %s\nCollateral changes: %s\nSession: %s\n' \
    "$flavor" "$site_label" "$site" "${compute_host:-scheduler-selected}" "$layout" \
    "$domain" "$bitmaps" "$collateral_root" "$collateral_changes" "$session_dir"
echo 'Only the named bitmaps/EBBs are selected. Domain and collateral choices are recorded for the domain runner.'
read -r -p 'Submit this MaskView session? [y/N] ' answer
case "$answer" in [yY]|[yY][eE][sS]) ;; *) echo 'Cancelled.'; exit 0 ;; esac

ion_args=(--group "$ion_group" --site "$site" --no-tty --unattended --daemon)
if [ -n "$compute_host" ]; then ion_args+=(--host "$compute_host"); fi
(
    set -C
    printf 'flavor=%s\nsite=%s\nhost=%s\nlayout=%s\ndomain=%s\nbitmaps=%s\ncollateral_root=%s\ncollateral_changes=%s\ncollateral_scope=NVL S28C C-die only\n' \
        "$flavor" "$site" "$compute_host" "$layout" "$domain" "$bitmaps" "$collateral_root" "$collateral_changes" > "$session_dir.inputs"
)
ion "${ion_args[@]}" -- wash -n "${wash_groups[@]}" -X timeout "$duration" env \
    "LM_PROJECT=${LM_PROJECT:-PQE_SID}" "AVALON_SOURCE=$avalon_source" \
    /bin/bash "$script_dir/launch_maskview.sh" "$layout" "$session_dir"
echo "Session inputs: $session_dir.inputs"
echo "After startup, check $session_dir/host.txt, maskview.pid, and maskview.log."