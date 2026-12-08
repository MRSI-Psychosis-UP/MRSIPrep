import json
import shutil
import tempfile
import unittest
from pathlib import Path

from mrsiprep.io.bids import BIDSLayout, Recording, _matches_filter, _normalize_mrsi_input_dir, load_bids_filters


class RecordingPrefixTests(unittest.TestCase):
    def test_includes_session_when_present(self):
        self.assertEqual(Recording("01", "01").prefix, "sub-01_ses-01")

    def test_omits_session_when_absent(self):
        self.assertEqual(Recording("01", None).prefix, "sub-01")


class LoadBidsFiltersTests(unittest.TestCase):
    def test_none_path_returns_empty_dict(self):
        self.assertEqual(load_bids_filters(None), {})

    def test_valid_t1w_filter_is_returned(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "filters.json"
            path.write_text(json.dumps({"t1w": {"acq": "mprage"}}))
            self.assertEqual(load_bids_filters(path), {"t1w": {"acq": "mprage"}})

    def test_unsupported_top_level_key_raises(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "filters.json"
            path.write_text(json.dumps({"bold": {"task": "rest"}}))
            with self.assertRaisesRegex(ValueError, "unsupported key"):
                load_bids_filters(path)

    def test_non_dict_top_level_raises(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "filters.json"
            path.write_text(json.dumps(["not", "a", "dict"]))
            with self.assertRaisesRegex(ValueError, "must contain a JSON object"):
                load_bids_filters(path)

    def test_malformed_json_raises(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "filters.json"
            path.write_text("{not valid json")
            with self.assertRaisesRegex(ValueError, "Could not parse"):
                load_bids_filters(path)


class MatchesFilterTests(unittest.TestCase):
    def test_matches_on_short_key(self):
        self.assertTrue(_matches_filter({"acq": "mprage"}, {"acq": "mprage"}))
        self.assertFalse(_matches_filter({"acq": "mprage"}, {"acq": "mp2rage"}))

    def test_matches_on_long_alias_key(self):
        self.assertTrue(_matches_filter({"acq": "mprage"}, {"acquisition": "mprage"}))

    def test_none_expected_requires_entity_absent(self):
        self.assertTrue(_matches_filter({}, {"run": None}))
        self.assertFalse(_matches_filter({"run": "01"}, {"run": None}))

    def test_all_keys_must_match(self):
        entities = {"acq": "mprage", "run": "02"}
        self.assertFalse(_matches_filter(entities, {"acq": "mprage", "run": "01"}))
        self.assertTrue(_matches_filter(entities, {"acq": "mprage", "run": "02"}))


class BidsLayoutFixture(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.bids_dir = Path(self._tmpdir.name)

    def tearDown(self):
        self._tmpdir.cleanup()

    def _touch(self, relative: str) -> Path:
        path = self.bids_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path


class DiscoverRecordingsTests(BidsLayoutFixture):
    def test_uses_participants_allsessions_tsv_when_present(self):
        (self.bids_dir / "participants_allsessions.tsv").write_text("subject\tsession\n01\t01\n02\t\n")
        layout = BIDSLayout(self.bids_dir)
        recordings = layout.discover_recordings()
        self.assertEqual([(r.subject, r.session) for r in recordings], [("01", "01"), ("02", None)])

    def test_scans_directory_tree_when_no_participants_file(self):
        self._touch("sub-01/ses-01/anat/sub-01_ses-01_T1w.nii.gz")
        self._touch("sub-01/ses-02/anat/sub-01_ses-02_T1w.nii.gz")
        self._touch("sub-02/anat/sub-02_T1w.nii.gz")  # sessionless subject
        layout = BIDSLayout(self.bids_dir)
        recordings = {(r.subject, r.session) for r in layout.discover_recordings()}
        self.assertEqual(recordings, {("01", "01"), ("01", "02"), ("02", None)})

    def test_ignores_non_directory_entries_matching_sub_glob(self):
        self._touch("sub-01/ses-01/anat/sub-01_ses-01_T1w.nii.gz")
        (self.bids_dir / "sub-not-a-dir").touch()  # a stray file, not a directory
        layout = BIDSLayout(self.bids_dir)
        recordings = layout.discover_recordings()
        self.assertEqual([(r.subject, r.session) for r in recordings], [("01", "01")])

    def test_falls_back_to_directory_scan_when_participants_file_is_undecodable(self):
        # Some projects keep this file encrypted at rest (e.g. GPG); its bytes
        # are not valid UTF-8/CSV, so this must not be a hard crash.
        (self.bids_dir / "participants_allsessions.tsv").write_bytes(b"\x85\x02\x50\xd9\x10\x00")
        self._touch("sub-01/ses-01/anat/sub-01_ses-01_T1w.nii.gz")
        layout = BIDSLayout(self.bids_dir)
        recordings = layout.discover_recordings()
        self.assertEqual([(r.subject, r.session) for r in recordings], [("01", "01")])

    def test_directory_scan_also_finds_sessions_under_a_separate_mrsi_input_dir(self):
        # A subject can have an empty/missing anat folder on bids_dir (e.g.
        # its T1w isn't on this tree) while its MRSI data, with its own
        # session, only exists under a separate --mrsi-input-dir. Scanning
        # bids_dir alone must not report that subject as sessionless just
        # because the participants file (GPG-encrypted here, as above) isn't
        # readable and MRSI data lives elsewhere.
        (self.bids_dir / "participants_allsessions.tsv").write_bytes(b"\x85\x02\x50\xd9\x10\x00")
        self._touch("sub-01/ses-01/anat/sub-01_ses-01_T1w.nii.gz")
        (self.bids_dir / "sub-02").mkdir()  # present but empty: no anat, no sessions

        mrsi_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, mrsi_dir, ignore_errors=True)
        mrsi_sub02 = mrsi_dir / "derivatives" / "mrsi-orig" / "sub-02" / "ses-05"
        mrsi_sub02.mkdir(parents=True)
        (mrsi_sub02 / "sub-02_ses-05_space-orig_met-CrPCr_desc-signal_mrsi.nii.gz").touch()

        layout = BIDSLayout(self.bids_dir, mrsi_input_dir=mrsi_dir)
        recordings = {(r.subject, r.session) for r in layout.discover_recordings()}
        self.assertEqual(recordings, {("01", "01"), ("02", "05")})


class RawT1Tests(BidsLayoutFixture):
    def test_returns_none_when_anat_dir_missing(self):
        layout = BIDSLayout(self.bids_dir)
        self.assertIsNone(layout.raw_t1("01", "01"))

    def test_excludes_desc_derivative_files(self):
        self._touch("sub-01/ses-01/anat/sub-01_ses-01_desc-brain_T1w.nii.gz")
        layout = BIDSLayout(self.bids_dir)
        self.assertIsNone(layout.raw_t1("01", "01"))

    def test_reference_name_takes_priority_over_scoring(self):
        self._touch("sub-01/ses-01/anat/sub-01_ses-01_acq-mprage_T1w.nii.gz")
        wanted = self._touch("sub-01/ses-01/anat/sub-01_ses-01_acq-lowres_T1w.nii.gz")
        layout = BIDSLayout(self.bids_dir)
        result = layout.raw_t1("01", "01", reference_name="acq-lowres")
        self.assertEqual(result, wanted)

    def test_mprage_and_run01_score_higher_than_plain(self):
        self._touch("sub-01/ses-01/anat/sub-01_ses-01_acq-other_T1w.nii.gz")
        best = self._touch("sub-01/ses-01/anat/sub-01_ses-01_acq-mprage_run-01_T1w.nii.gz")
        layout = BIDSLayout(self.bids_dir)
        self.assertEqual(layout.raw_t1("01", "01"), best)

    def test_t1w_filter_excludes_non_matching_candidates(self):
        self._touch("sub-01/ses-01/anat/sub-01_ses-01_acq-mprage_T1w.nii.gz")
        wanted = self._touch("sub-01/ses-01/anat/sub-01_ses-01_acq-mp2rage_T1w.nii.gz")
        layout = BIDSLayout(self.bids_dir, filters={"t1w": {"acq": "mp2rage"}})
        self.assertEqual(layout.raw_t1("01", "01"), wanted)


class T1Tests(BidsLayoutFixture):
    def test_existing_path_pattern_returned_directly(self):
        with tempfile.NamedTemporaryFile(suffix=".nii.gz") as tmp:
            layout = BIDSLayout(self.bids_dir)
            self.assertEqual(layout.t1("01", "01", pattern=tmp.name), Path(tmp.name).resolve())

    def test_matches_skullstrip_derivative_first(self):
        derivative = self._touch("derivatives/skullstrip/sub-01/ses-01/sub-01_ses-01_desc-brain_T1w.nii.gz")
        self._touch("sub-01/ses-01/anat/sub-01_ses-01_desc-brain_T1w.nii.gz")
        layout = BIDSLayout(self.bids_dir)
        self.assertEqual(layout.t1("01", "01"), derivative)

    def test_falls_back_to_raw_t1_when_pattern_matches_nothing(self):
        raw = self._touch("sub-01/ses-01/anat/sub-01_ses-01_T1w.nii.gz")
        layout = BIDSLayout(self.bids_dir)
        self.assertEqual(layout.t1("01", "01", pattern="desc-brain_T1w"), raw)


class T1SelectorTests(BidsLayoutFixture):
    """--t1 as comma-separated patterns, a file path or a per-recording table."""

    def setUp(self):
        super().setUp()
        anat = "sub-01/ses-V1/anat/sub-01_ses-V1"
        self.mprage = self._touch(f"{anat}_acq-mprage_T1w.nii.gz")
        self.memprage = self._touch(f"{anat}_acq-memprage_T1w.nii.gz")
        self.unit1 = self._touch(f"{anat}_acq-mp2rage_UNIT1.nii.gz")

    def _table(self, text: str, suffix: str = ".tsv") -> str:
        path = self.bids_dir / f"t1{suffix}"
        path.write_text(text)
        return str(path)

    def test_comma_patterns_are_tried_in_order(self):
        layout = BIDSLayout(self.bids_dir, t1_selector="acq-nothing_T1w, acq-mp2rage_UNIT1, acq-mprage_T1w")
        self.assertEqual(layout.t1("01", "V1"), self.unit1)
        self.assertEqual(layout.raw_t1("01", "V1"), self.unit1)

    def test_raw_t1_follows_the_pattern_over_its_own_scoring(self):
        # Scoring alone picks acq-memprage (alphabetically first of the two).
        self.assertEqual(BIDSLayout(self.bids_dir).raw_t1("01", "V1"), self.memprage)
        layout = BIDSLayout(self.bids_dir, t1_selector="acq-mprage_T1w")
        self.assertEqual(layout.raw_t1("01", "V1"), self.mprage)
        self.assertEqual(layout.t1("01", "V1"), self.mprage)

    def test_bids_filter_still_applies_to_pattern_matches(self):
        layout = BIDSLayout(self.bids_dir, filters={"t1w": {"acq": "memprage"}}, t1_selector="_T1w")
        self.assertEqual(layout.raw_t1("01", "V1"), self.memprage)

    def test_file_path_relative_to_the_dataset(self):
        layout = BIDSLayout(self.bids_dir, t1_selector="sub-01/ses-V1/anat/sub-01_ses-V1_acq-mprage_T1w.nii.gz")
        self.assertEqual(layout.raw_t1("01", "V1"), self.mprage.resolve())
        self.assertEqual(layout.missing_t1_files("01", "V1"), [])

    def test_table_rows_per_session_and_per_subject(self):
        self._touch("sub-01/ses-V2/anat/sub-01_ses-V2_acq-mprage_T1w.nii.gz")
        other = self._touch("sub-02/ses-V1/anat/sub-02_ses-V1_acq-bravo_T1w.nii.gz")
        table = self._table(
            "participant_id\tsession\tt1\n"
            f"sub-01\tV1\t{self.unit1}\n"
            "02\t\tacq-nothing,acq-bravo\n"
        )
        layout = BIDSLayout(self.bids_dir, t1_selector=table)
        self.assertEqual(layout.t1("01", "V1"), self.unit1.resolve())
        self.assertEqual(layout.t1("02", "V1"), other)
        # No row for sub-01 ses-V2: the usual choice applies.
        self.assertEqual(layout.t1_candidates("01", "V2", table), [])
        self.assertEqual(layout.t1("01", "V2").name, "sub-01_ses-V2_acq-mprage_T1w.nii.gz")

    def test_csv_table(self):
        table = self._table('subject,ses,t1w\n01,V1,"acq-nothing,acq-mprage_T1w"\n', suffix=".csv")
        self.assertEqual(BIDSLayout(self.bids_dir, t1_selector=table).raw_t1("01", "V1"), self.mprage)

    def test_missing_file_in_table_is_reported(self):
        table = self._table(f"sub\tses\tt1\n01\tV1\t{self.bids_dir}/gone_T1w.nii.gz\n")
        layout = BIDSLayout(self.bids_dir, t1_selector=table)
        self.assertEqual(layout.missing_t1_files("01", "V1"), [f"{self.bids_dir}/gone_T1w.nii.gz"])

    def test_patterns_that_match_nothing_are_not_reported_missing(self):
        layout = BIDSLayout(self.bids_dir, t1_selector="acq-nothing_T1w")
        self.assertEqual(layout.missing_t1_files("01", "V1"), [])


class BrainMaskTests(BidsLayoutFixture):
    def test_returns_none_when_root_missing(self):
        layout = BIDSLayout(self.bids_dir)
        self.assertIsNone(layout.brain_mask("01", "01"))

    def test_finds_first_matching_pattern(self):
        wanted = self._touch("derivatives/skullstrip/sub-01/ses-01/sub-01_ses-01_desc-brain_mask.nii.gz")
        layout = BIDSLayout(self.bids_dir)
        self.assertEqual(layout.brain_mask("01", "01"), wanted)


class Cat12ProbsegTests(BidsLayoutFixture):
    def test_returns_none_when_root_missing(self):
        layout = BIDSLayout(self.bids_dir)
        self.assertIsNone(layout.cat12_probseg("01", "01", 1))

    def test_finds_indexed_probseg(self):
        wanted = self._touch("derivatives/cat12/sub-01/ses-01/sub-01_ses-01_desc-p2_T1w.nii.gz")
        layout = BIDSLayout(self.bids_dir)
        self.assertEqual(layout.cat12_probseg("01", "01", 2), wanted)
        self.assertIsNone(layout.cat12_probseg("01", "01", 3))


class MrsiMapTests(BidsLayoutFixture):
    def test_direct_filename_match(self):
        wanted = self._touch("derivatives/mrsi-orig/sub-01/ses-01/sub-01_ses-01_space-orig_met-CrPCr_desc-signal_mrsi.nii.gz")
        layout = BIDSLayout(self.bids_dir)
        result = layout.mrsi_map("01", "01", desc="signal", met="CrPCr", space="orig")
        self.assertEqual(result, wanted)

    def test_falls_back_to_mrsiprep_output_tree_when_primary_empty(self):
        wanted = self._touch(
            "derivatives/mrsiprep/sub-01/ses-01/mrsi/orig/sub-01_ses-01_space-orig_met-CrPCr_desc-signal_mrsi.nii.gz"
        )
        layout = BIDSLayout(self.bids_dir)
        result = layout.mrsi_map("01", "01", desc="signal", met="CrPCr", space="orig")
        self.assertEqual(result, wanted)

    def test_returns_none_when_nothing_matches(self):
        layout = BIDSLayout(self.bids_dir)
        self.assertIsNone(layout.mrsi_map("01", "01", desc="signal", met="CrPCr"))

    def test_metabolite_alias_fallback(self):
        # NAA is a documented alias target for NAANAAG in METABOLITE_ALIASES.
        from mrsiprep.config.defaults import METABOLITE_ALIASES

        met, aliases = next((m, a) for m, a in METABOLITE_ALIASES.items() if a)
        alias = aliases[0]
        wanted = self._touch(f"derivatives/mrsi-orig/sub-01/ses-01/sub-01_ses-01_space-orig_met-{alias}_desc-signal_mrsi.nii.gz")
        layout = BIDSLayout(self.bids_dir)
        result = layout.mrsi_map("01", "01", desc="signal", met=met, space="orig")
        self.assertEqual(result, wanted)


class NormalizeMrsiInputDirTests(unittest.TestCase):
    def test_root_path_passes_through_unchanged(self):
        self.assertEqual(_normalize_mrsi_input_dir("/data/project"), Path("/data/project"))

    def test_docker_mount_and_project_names_are_not_stripped(self):
        for path in ("/mrsi-input", "/data/mrsi-study", "/data/sub-study", "/data/ses-study", "/data/mrsi"):
            with self.subTest(path=path):
                self.assertEqual(_normalize_mrsi_input_dir(path), Path(path))

    def test_derivatives_folder_resolves_to_project_root(self):
        self.assertEqual(_normalize_mrsi_input_dir("/data/project/derivatives"), Path("/data/project"))

    def test_strips_trailing_derivatives_mrsi_space(self):
        self.assertEqual(_normalize_mrsi_input_dir("/data/project/derivatives/mrsi-orig"), Path("/data/project"))

    def test_trailing_slash_does_not_change_the_result(self):
        self.assertEqual(_normalize_mrsi_input_dir("/data/project/derivatives/mrsi-orig/"), Path("/data/project"))

    def test_different_space_name_is_also_stripped(self):
        self.assertEqual(_normalize_mrsi_input_dir("/data/project/derivatives/mrsi-mni"), Path("/data/project"))

    def test_subject_session_folder_resolves_to_project_root(self):
        self.assertEqual(
            _normalize_mrsi_input_dir("/data/mrsi-study/derivatives/mrsi-orig/sub-01/ses-01"),
            Path("/data/mrsi-study"),
        )


class MrsiInputDirTests(BidsLayoutFixture):
    def test_defaults_to_bids_dir_when_unset(self):
        layout = BIDSLayout(self.bids_dir)
        self.assertEqual(layout.mrsi_root, self.bids_dir)

    def test_mrsi_map_reads_from_custom_mrsi_input_dir(self):
        other_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, other_dir, ignore_errors=True)
        wanted = other_dir / "derivatives/mrsi-orig/sub-01/ses-01/sub-01_ses-01_space-orig_met-CrPCr_desc-signal_mrsi.nii.gz"
        wanted.parent.mkdir(parents=True)
        wanted.touch()
        # Something of the same name under bids_dir must NOT be picked instead.
        self._touch("derivatives/mrsi-orig/sub-01/ses-01/sub-01_ses-01_space-orig_met-CrPCr_desc-signal_mrsi.nii.gz")

        layout = BIDSLayout(self.bids_dir, mrsi_input_dir=other_dir)
        result = layout.mrsi_map("01", "01", desc="signal", met="CrPCr", space="orig")
        self.assertEqual(result, wanted)

    def test_raw_t1_still_reads_from_bids_dir_when_mrsi_input_dir_set(self):
        other_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, other_dir, ignore_errors=True)
        wanted = self._touch("sub-01/ses-01/anat/sub-01_ses-01_T1w.nii.gz")

        layout = BIDSLayout(self.bids_dir, mrsi_input_dir=other_dir)
        self.assertEqual(layout.raw_t1("01", "01"), wanted)

    def test_mrsi_map_reads_from_project_named_mrsi_input(self):
        other_dir = self.bids_dir / "mrsi-input"
        wanted = self._touch(
            "mrsi-input/derivatives/mrsi-orig/sub-01/ses-01/"
            "sub-01_ses-01_space-orig_met-CrPCr_desc-signal_mrsi.nii.gz"
        )
        layout = BIDSLayout(self.bids_dir, mrsi_input_dir=other_dir)
        self.assertEqual(layout.mrsi_map("01", "01", desc="signal", met="CrPCr"), wanted)

    def test_accepts_the_mrsi_orig_data_folder_directly_without_doubling_it(self):
        # Pointing --mrsi-input-dir at the folder the files actually live in
        # (rather than its bids_dir-equivalent root) is a natural thing to
        # do; it must resolve to the same root as passing that root itself,
        # not look under <value>/derivatives/mrsi-orig/derivatives/mrsi-orig.
        other_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, other_dir, ignore_errors=True)
        wanted = other_dir / "derivatives/mrsi-orig/sub-01/ses-01/sub-01_ses-01_space-orig_met-CrPCr_desc-signal_mrsi.nii.gz"
        wanted.parent.mkdir(parents=True)
        wanted.touch()

        layout = BIDSLayout(self.bids_dir, mrsi_input_dir=other_dir / "derivatives" / "mrsi-orig")
        self.assertEqual(layout.mrsi_root, other_dir)
        result = layout.mrsi_map("01", "01", desc="signal", met="CrPCr", space="orig")
        self.assertEqual(result, wanted)


class TransformTests(BidsLayoutFixture):
    def test_forward_mrsi_transform_paths(self):
        layout = BIDSLayout(self.bids_dir)
        forward = layout.transform("01", "01", "mrsi", direction="forward")
        self.assertEqual(
            [p.name for p in forward],
            ["sub-01_ses-01_desc-mrsi_to_t1w.syn.nii.gz", "sub-01_ses-01_desc-mrsi_to_t1w.affine.mat"],
        )

    def test_inverse_mrsi_transform_includes_affine_inv(self):
        layout = BIDSLayout(self.bids_dir)
        inverse = layout.transform("01", "01", "mrsi", direction="inverse")
        names = [p.name for p in inverse]
        self.assertIn("sub-01_ses-01_desc-mrsi_to_t1w.affine_inv.mat", names)
        self.assertIn("sub-01_ses-01_desc-mrsi_to_t1w.syn_inv.nii.gz", names)

    def test_template_stage_has_no_forced_affine_inv(self):
        layout = BIDSLayout(self.bids_dir)
        # has_inv_affine=False for "t1-template": affine_inv only included if it actually exists on disk.
        inverse = layout.transform("01", "01", "t1-template", direction="inverse")
        names = [p.name for p in inverse]
        self.assertNotIn("sub-01_ses-01_desc-t1w_to_template.affine_inv.mat", names)

    def test_template_stage_includes_affine_inv_when_present_on_disk(self):
        self._touch("derivatives/mrsiprep/sub-01/ses-01/transforms/anat/sub-01_ses-01_desc-t1w_to_template.affine_inv.mat")
        layout = BIDSLayout(self.bids_dir)
        inverse = layout.transform("01", "01", "t1-template", direction="inverse")
        names = [p.name for p in inverse]
        self.assertIn("sub-01_ses-01_desc-t1w_to_template.affine_inv.mat", names)

    def test_template_mni_stage_uses_ses_all(self):
        layout = BIDSLayout(self.bids_dir)
        forward = layout.transform("01", None, "template-mni", direction="forward")
        self.assertTrue(all("ses-all" in str(p) for p in forward))
        self.assertTrue(all(p.name.startswith("sub-01_ses-all_desc-template_to_mni") for p in forward))

    def test_unsupported_stage_raises(self):
        layout = BIDSLayout(self.bids_dir)
        with self.assertRaisesRegex(ValueError, "Unsupported transform stage"):
            layout.transform("01", "01", "bogus-stage")


class ChimeraAtlasTests(BidsLayoutFixture):
    def test_returns_none_when_root_missing(self):
        layout = BIDSLayout(self.bids_dir)
        self.assertIsNone(layout.chimera_atlas("01", "01", "LFMIHIFIFF", 3))

    def test_t1w_space_normalizes_to_orig_token(self):
        wanted = self._touch(
            "derivatives/chimera-atlases/sub-01/ses-01/anat/sub-01_ses-01_space-orig_atlas-chimeraLFMIHIFIFF_desc-scale3grow2mm_dseg.nii.gz"
        )
        layout = BIDSLayout(self.bids_dir)
        result = layout.chimera_atlas("01", "01", "LFMIHIFIFF", 3, grow=2, space="T1w")
        self.assertEqual(result, wanted)


if __name__ == "__main__":
    unittest.main()
