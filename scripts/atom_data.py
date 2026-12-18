import os


def default_results_root(repo_parent=None):
    if repo_parent is None:
        repo_parent = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    candidates = (
        os.path.join(repo_parent, "L2P_generation", "L2P_generation_results"),
        os.path.join(repo_parent, "NVLS28C_N2P_L2P_db", "L2P_generation", "L2P_generation_results"),
    )
    return next((path for path in candidates if os.path.isdir(path)), candidates[0])


def default_atom_root(name, repo_parent=None):
    return os.path.join(default_results_root(repo_parent), name)


def custom_cma_input_root(root):
    candidates = (os.path.join(root, "..", "atom_rf"), os.path.join(root, "..", "atom_ebb"))
    return next((path for path in candidates if os.path.isdir(os.path.join(path, "l2r"))), candidates[0])


def default_atom_collateral_root(name, repo_parent=None):
    domain = {"atom_ebb": "atom_rf", "atom_cma": "atom_cma"}.get(name, name)
    results_root = default_results_root(repo_parent)
    candidates = (
        os.path.join(os.path.dirname(results_root), "input_collaterals", domain),
        os.path.join(results_root, name),
    )
    return next((path for path in candidates if os.path.isdir(path)), candidates[0])