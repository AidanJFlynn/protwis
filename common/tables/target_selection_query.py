#Base imports
from collections import defaultdict

#Django Framework imports
from django.db.models import Count

#GPCRdb imports
from ligand.models import AssayExperiment
from protein.models import Protein, ProteinCouplings
from structure.models import Structure


###########################
# Target Selection Table  #
###########################

# G protein families shown as coupling columns: family name (ProteinCouplings.g_protein.name) -> model field
GPROTEIN_COLUMNS = {
    'Gs': 'gs',
    'Gi/o': 'gio',
    'Gq/11': 'gq11',
    'G12/13': 'g1213',
}

# Coupling data source, limited to the Guide to Pharmacology until the other transduction sources are consolidated
COUPLING_SOURCE = 'GuideToPharma'


def _receptor_queryset():
    """Wild-type GPCRs: one per receptor family, the human protein, or the first protein (by id) for families without a human ortholog.

    Returns (proteins, slugs of the families without a human ortholog). Ports the row scope of the legacy common.views.getTargetTable().
    """
    base = (
        Protein.objects
        .filter(sequence_type__slug="wt", family__slug__startswith="0")
        .select_related("family__parent__parent__parent", "species")
        .prefetch_related("genes", "web_links__web_resource")  # Gene is ordered by position, so the first one is the primary gene
    )

    proteins = {}
    for protein in base.filter(species__common_name="Human").order_by("id"):
        proteins.setdefault(protein.family.slug, protein)

    missing_slugs = set()
    for protein in base.exclude(family__slug__in=list(proteins)).order_by("id"):
        if protein.family.slug not in proteins:
            proteins[protein.family.slug] = protein
            missing_slugs.add(protein.family.slug)

    return list(proteins.values()), missing_slugs


def _pdb_codes_by_family():
    """Sorted PDB codes of the experimental structures of each receptor family, keyed by family id."""
    pdb_codes = defaultdict(list)
    structures = (
        Structure.objects
        .filter(structure_type__origin='experiment')
        .values_list("pdb_code__index", "protein_conformation__protein__family_id")
    )
    for pdb_code, family_id in structures:
        pdb_codes[family_id].append(pdb_code)
    return {family_id: sorted(codes) for family_id, codes in pdb_codes.items()}


def _ligand_counts_by_family_slug():
    """Number of distinct ligands with assay data for each receptor family, keyed by family slug."""
    counts = (
        AssayExperiment.objects
        .values("protein__family__slug")
        .annotate(num_ligands=Count("ligand", distinct=True))
    )
    return {entry["protein__family__slug"]: entry["num_ligands"] for entry in counts}


def _couplings_by_entry_name():
    """GtoP transduction ("Primary"/"Secondary") per G protein family, keyed by protein entry name."""
    couplings = defaultdict(dict)
    rows = (
        ProteinCouplings.objects
        .filter(source=COUPLING_SOURCE, g_protein__name__in=list(GPROTEIN_COLUMNS))
        .values_list("protein__entry_name", "g_protein__name", "transduction")
    )
    for entry_name, gprotein, transduction in rows:
        if transduction:
            couplings[entry_name][gprotein] = _transduction_display(transduction)
    return couplings


def _transduction_display(transduction):
    """Legacy display rule: transduction capitalised (str.capitalize, e.g. "primary" -> "Primary")."""
    return transduction.capitalize()


def _class_display(receptor_class):
    """Legacy display rule: the first word of the class short name (e.g. "A (Rhodopsin)" -> "A")."""
    return receptor_class.split(' ')[0]


def _gtp_display(family_name):
    """Legacy display rule: the receptor (family) name with "receptor" removed (e.g. "5-HT<sub>1A</sub> receptor" -> "5-HT<sub>1A</sub>")."""
    return family_name.replace("receptor", '').strip()


def _web_link_index(protein, slug):
    """Index of the protein's first web link to the given web resource (from the prefetched links), or None."""
    for link in protein.web_links.all():
        if link.web_resource.slug == slug:
            return link.index
    return None


#------------#
# Main Query #
#------------#
def TargetSelectionTableRows():
    """Rows for table_provider.TargetSelectionTable, one per receptor (protein family).

    Names that may contain HTML (receptor_family, gtp_name) are returned as HTML;
    the build command splits them into plain text and formatting.
    """
    proteins, missing_slugs = _receptor_queryset()
    pdb_codes = _pdb_codes_by_family()
    ligand_counts = _ligand_counts_by_family_slug()
    couplings = _couplings_by_entry_name()

    rows = []
    for protein in proteins:
        family = protein.family
        gene = next(iter(protein.genes.all()), None)
        family_pdb_codes = pdb_codes.get(family.id, [])
        protein_couplings = couplings.get(protein.entry_name, {})

        row = {
            ## Selection
            'family_slug': family.slug,
            'uniprot_entry_name': protein.entry_name,
            'entry_name_short': protein.entry_name.split("_")[0],
            'has_human_ortholog': family.slug not in missing_slugs,

            ## Receptor classification
            'receptor_class': _class_display(family.parent.parent.parent.short()),
            'ligand_type': family.parent.parent.short(),
            'receptor_family': family.parent.short(),
            'uniprot_name': protein.entry_short(),
            'uniprot_accession': protein.accession,  # the legacy table used the protein's UniProt web link, whose index is "AC" for many proteins
            'gene_name': gene.name if gene else None,
            'gene_entrez_id': str(gene.entrez_id) if gene and gene.entrez_id else None,
            'gtp_name': _gtp_display(family.name),
            'gtp_id': _web_link_index(protein, 'gtop'),

            ## Ligands
            'ligand_count': ligand_counts.get(family.slug, 0),

            ## Structures
            'structure_count': len(family_pdb_codes),
            'pdb_codes': family_pdb_codes,
        }

        ## G protein coupling
        for gprotein, field in GPROTEIN_COLUMNS.items():
            row[field] = protein_couplings.get(gprotein)

        rows.append(row)

    return rows
