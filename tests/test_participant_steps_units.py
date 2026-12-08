"""Tests for the per-stage `_step_*` orchestration functions in
workflows/participant.py, plus `_build_subject_templates`. These wrap calls
into the various workflow modules (already unit-tested on their own) behind
a `with debug.step(...)` context manager -- the thing worth verifying here
is the data threading and parcellation_mode/tissue_backend/no_pvc gating
logic itself, so
every collaborator is mocked.
"""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from mrsiprep.cli.parser import parse_args as _parse_args
from mrsiprep.io.bids import Recording
from mrsiprep.parcellation.base import ParcellationResult
from mrsiprep.workflows import participant as P

_REQUIRED_ARGS = ["--metabolites", "CrPCr", "--ref-met", "CrPCr"]
_METADATA_DIR = tempfile.TemporaryDirectory()
_METADATA_PATH = Path(_METADATA_DIR.name) / "mrsinmrs.json"
_METADATA_PATH.write_text(json.dumps({"CommonMetadata": {"Nucleus": "1H", "QuantificationTool": "lcmodel", "LinewidthUnit": "Hz", "CRLBUnit": "percent"}}))


def tearDownModule():
    _METADATA_DIR.cleanup()


def make_config(argv, **overrides):
    cfg = _parse_args(argv + _REQUIRED_ARGS + ["--mrsinmrs-file", str(_METADATA_PATH)])
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def _debug():
    return MagicMock()


class BuildSubjectTemplatesTests(unittest.TestCase):
    def setUp(self):
        self.config = make_config(["/tmp/bids", "/tmp/out", "participant"], longitudinal=True)
        self.debug = _debug()

    def test_single_session_subject_is_skipped(self):
        with patch("mrsiprep.io.bids.BIDSLayout"), patch(
            "mrsiprep.registration.subject_template.build_subject_template"
        ) as build_fn:
            templates = P._build_subject_templates(self.config, [Recording("01", "01")], self.debug)
        self.assertEqual(templates, {})
        build_fn.assert_not_called()

    def test_session_less_recording_is_ignored(self):
        with patch("mrsiprep.io.bids.BIDSLayout"), patch(
            "mrsiprep.registration.subject_template.build_subject_template"
        ) as build_fn:
            templates = P._build_subject_templates(self.config, [Recording("01", None)], self.debug)
        self.assertEqual(templates, {})
        build_fn.assert_not_called()

    def test_multi_session_subject_builds_one_template(self):
        ready = [Recording("01", "01"), Recording("01", "02")]
        anat_01 = SimpleNamespace(registration_t1w=Path("/deriv/ses-01_T1w.nii.gz"))
        anat_02 = SimpleNamespace(registration_t1w=Path("/deriv/ses-02_T1w.nii.gz"))
        # _build_subject_templates stayed in participant.py, so it resolves
        # these from that module's namespace (the steps are re-exported there).
        with patch("mrsiprep.io.bids.BIDSLayout"), patch(
            "mrsiprep.workflows.participant.validate_recording", return_value=(Path("t1"), object())
        ), patch(
            "mrsiprep.workflows.participant._step_tissue_segmentation", return_value=(Path("t1"), None, None, None)
        ), patch(
            "mrsiprep.workflows.participant._step_anatomical_prep", side_effect=[anat_01, anat_02]
        ), patch(
            "mrsiprep.registration.subject_template.build_subject_template", return_value="template-01"
        ) as build_fn:
            templates = P._build_subject_templates(self.config, ready, self.debug)

        self.assertEqual(templates, {"01": "template-01"})
        build_fn.assert_called_once_with(self.config, "01", {"01": anat_01.registration_t1w, "02": anat_02.registration_t1w})


class StepTissueSegmentationTests(unittest.TestCase):
    def _cfg(self, tissue_backend, **overrides):
        return make_config(["/tmp/bids", "/tmp/out", "participant", "--tissue-backend", tissue_backend], **overrides)

    def test_synthseg_fast_raises_without_raw_t1(self):
        config = self._cfg("synthseg-fast")
        with self.assertRaisesRegex(FileNotFoundError, "SynthSeg\\+FAST segmentation"):
            P._step_tissue_segmentation(config, "01", "01", None, Path("t1"), _debug())

    def test_synthseg_fast_always_overrides_brain_and_mask_regardless_of_registration_target(self):
        # Confirmed decision: unconditional override, matching the single
        # unified branch -- not gated on --registration-t1-target at all.
        for target in ("brain", "raw", "brain-csf"):
            config = self._cfg("synthseg-fast", registration_t1_target=target)
            with patch("mrsiprep.workflows.steps.segment_t1_synthseg_fast") as seg, patch(
                "mrsiprep.workflows.steps.synthseg_fast_brain_path", return_value=Path("brain")
            ), patch(
                "mrsiprep.workflows.steps.synthseg_fast_brain_mask_path", return_value=Path("brain_mask")
            ), patch(
                "mrsiprep.workflows.steps.synthseg_fast_csf_probseg_path", return_value=Path("p3")
            ):
                t1_path, _tissue, p3, mask = P._step_tissue_segmentation(config, "01", "01", Path("raw"), Path("orig_t1"), _debug())
            seg.assert_called_once_with(config, "01", "01", Path("raw"))
            self.assertEqual(t1_path, Path("brain"), msg=target)
            self.assertEqual(mask, Path("brain_mask"), msg=target)
            self.assertEqual(p3, Path("p3"), msg=target)

    def test_existing_backend_is_a_no_op(self):
        config = self._cfg("existing")
        t1_path, tissue, p3, mask = P._step_tissue_segmentation(config, "01", "01", Path("raw"), Path("orig_t1"), _debug())
        self.assertEqual(t1_path, Path("orig_t1"))
        self.assertIsNone(tissue)
        self.assertIsNone(p3)
        self.assertIsNone(mask)

    def test_none_backend_is_a_no_op(self):
        # Previously always forced to synthseg-fast under mni-norm regardless
        # of --tissue-backend; now genuinely skips tissue segmentation.
        config = self._cfg("none")
        t1_path, tissue, p3, mask = P._step_tissue_segmentation(config, "01", "01", None, Path("orig_t1"), _debug())
        self.assertEqual(t1_path, Path("orig_t1"))
        self.assertIsNone(tissue)
        self.assertIsNone(p3)
        self.assertIsNone(mask)


class StepAnatomicalPrepTests(unittest.TestCase):
    def test_delegates_to_prepare_anatomical(self):
        config = SimpleNamespace()
        with patch("mrsiprep.workflows.steps.prepare_anatomical", return_value="anat-result") as prep:
            result = P._step_anatomical_prep(config, "01", "01", Path("t1"), Path("p3"), Path("mask"), _debug())
        prep.assert_called_once_with(config, "01", "01", Path("t1"), p3_override=Path("p3"), brain_mask_override=Path("mask"))
        self.assertEqual(result, "anat-result")


class StepMrsiLoadTests(unittest.TestCase):
    def _load(self):
        return SimpleNamespace(raw_maps={"raw": 1})

    def test_threads_anat_registration_t1w_through_as_t1_path(self):
        anat = SimpleNamespace(registration_t1w=Path("t1.nii.gz"))
        with patch("mrsiprep.workflows.steps.run_mrsi_load_workflow", return_value=self._load()) as run_load:
            P._step_mrsi_load(SimpleNamespace(), "01", "01", object(), _debug(), anat=anat)
        run_load.assert_called_once_with(unittest.mock.ANY, "01", "01", unittest.mock.ANY, t1_path=Path("t1.nii.gz"))

    def test_t1_path_is_none_without_anat(self):
        with patch("mrsiprep.workflows.steps.run_mrsi_load_workflow", return_value=self._load()) as run_load:
            P._step_mrsi_load(SimpleNamespace(), "01", "01", object(), _debug())
        run_load.assert_called_once_with(unittest.mock.ANY, "01", "01", unittest.mock.ANY, t1_path=None)


class StepSpikeFilterTests(unittest.TestCase):
    def _load(self):
        return SimpleNamespace(raw_maps={"raw": 1})

    def _filtered(self):
        return SimpleNamespace(preproc_maps={"preproc": 1})

    def test_wires_qc_sections(self):
        with patch("mrsiprep.workflows.steps.run_spike_filter_workflow", return_value=self._filtered()), patch(
            "mrsiprep.workflows.steps.build_mrsi_raw_qc_sections", return_value=["raw"]
        ), patch(
            "mrsiprep.workflows.steps.build_mrsi_preproc_qc_sections", return_value=["preproc"]
        ):
            filtered, qc_raw, qc_preproc = P._step_spike_filter(SimpleNamespace(), "01", "01", self._load(), _debug())
        self.assertEqual(qc_raw, ["raw"])
        self.assertEqual(qc_preproc, ["preproc"])


class StepT1WaterCorrectionTests(unittest.TestCase):
    def _water(self, provenance=None):
        return SimpleNamespace(corrected_maps={"corrected": 1}, provenance=provenance)

    def test_without_t1_correction_skips_that_qc_section(self):
        load = SimpleNamespace()
        filtered = SimpleNamespace(preproc_maps={"preproc": 1})
        with patch("mrsiprep.workflows.steps.run_t1_saturation_correction_workflow", return_value=self._water()), patch(
            "mrsiprep.workflows.steps.build_t1_correction_qc_sections"
        ) as t1_corr:
            water, qc_t1corr = P._step_t1_saturation_correction(SimpleNamespace(), "01", "01", load, filtered, _debug())
        t1_corr.assert_not_called()
        self.assertIsNone(qc_t1corr)

    def test_with_t1_correction_builds_that_qc_section(self):
        load = SimpleNamespace()
        filtered = SimpleNamespace(preproc_maps={"preproc": 1})
        water_obj = self._water(provenance="prov")
        with patch("mrsiprep.workflows.steps.run_t1_saturation_correction_workflow", return_value=water_obj), patch(
            "mrsiprep.workflows.steps.build_t1_correction_qc_sections", return_value=["t1corr"]
        ) as t1_corr:
            _water, qc_t1corr = P._step_t1_saturation_correction(SimpleNamespace(), "01", "01", load, filtered, _debug())
        t1_corr.assert_called_once()
        self.assertEqual(qc_t1corr, ["t1corr"])


class StepMrsiReferenceTests(unittest.TestCase):
    def test_delegates_to_run_mrsi_reference_workflow(self):
        load = SimpleNamespace()
        filtered = SimpleNamespace()
        water = SimpleNamespace()
        inputs = SimpleNamespace()
        with patch("mrsiprep.workflows.steps.run_mrsi_reference_workflow", return_value="mrsi_reference_obj") as run_reference:
            result = P._step_mrsi_reference(SimpleNamespace(), "01", "01", load, filtered, water, inputs, _debug())
        run_reference.assert_called_once_with(unittest.mock.ANY, "01", "01", load, filtered, water, inputs)
        self.assertEqual(result, "mrsi_reference_obj")


class StepMrsiQualityTests(unittest.TestCase):
    def test_delegates_to_run_mrsi_quality_workflow(self):
        water = SimpleNamespace()
        inputs = SimpleNamespace()
        brainmask = Path("brainmask.nii.gz")
        mrsinmrs_resolved = {"MagneticFieldStrength": 3.0}
        with patch("mrsiprep.workflows.steps.run_mrsi_quality_workflow", return_value="mrsi_quality_obj") as run_quality:
            result = P._step_mrsi_quality(SimpleNamespace(), "01", "01", water, inputs, brainmask, mrsinmrs_resolved, _debug())
        run_quality.assert_called_once_with(unittest.mock.ANY, "01", "01", water, inputs, brainmask, mrsinmrs_resolved)
        self.assertEqual(result, "mrsi_quality_obj")


class StepVentricleQcTests(unittest.TestCase):
    def test_scores_against_the_reference_built_from_the_inverse_transform(self):
        mrsi = SimpleNamespace(reference=Path("ref.nii.gz"), raw_maps={"CrPCr": Path("cr.nii.gz")})
        registration = SimpleNamespace(mrsi_to_t1=SimpleNamespace(inverse=[Path("a.mat"), Path("w.nii.gz")]))
        with patch("mrsiprep.workflows.steps.ventricle_reference_mask", return_value=Path("vent.nii.gz")) as ref, patch(
            "mrsiprep.workflows.steps.build_ventricle_qc_sections", return_value=["ventricle"]
        ) as build:
            result = P._step_ventricle_qc(SimpleNamespace(), "01", "01", Path("t1.nii.gz"), mrsi, registration)
        ref.assert_called_once_with(unittest.mock.ANY, "01", "01", Path("t1.nii.gz"), Path("ref.nii.gz"), [Path("a.mat"), Path("w.nii.gz")])
        build.assert_called_once_with(
            unittest.mock.ANY, "01", "01", mrsi.raw_maps, reference_ventricles=Path("vent.nii.gz"), prior_probability=None
        )
        self.assertEqual(result, ["ventricle"])

    def test_places_the_prior_through_both_registrations_when_available(self):
        mrsi = SimpleNamespace(reference=Path("ref.nii.gz"), raw_maps={"CrPCr": Path("cr.nii.gz")})
        registration = SimpleNamespace(
            mrsi_to_t1=SimpleNamespace(inverse=[Path("a.mat"), Path("w.nii.gz")]),
            t1_to_mni=SimpleNamespace(inverse=[Path("b.mat"), Path("v.nii.gz")]),
        )
        with patch("mrsiprep.workflows.steps.ventricle_reference_mask", return_value=Path("vent.nii.gz")), patch(
            "mrsiprep.workflows.steps.ventricle_prior", return_value=Path("prior.nii.gz")
        ) as prior, patch("mrsiprep.workflows.steps.build_ventricle_qc_sections", return_value=[]) as build:
            P._step_ventricle_qc(SimpleNamespace(), "01", "01", Path("t1.nii.gz"), mrsi, registration)
        prior.assert_called_once_with(
            unittest.mock.ANY, "01", "01", Path("t1.nii.gz"), Path("ref.nii.gz"),
            [Path("b.mat"), Path("v.nii.gz")], [Path("a.mat"), Path("w.nii.gz")],
        )
        self.assertEqual(build.call_args.kwargs["prior_probability"], Path("prior.nii.gz"))

    def test_without_registration_renders_without_a_reference(self):
        mrsi = SimpleNamespace(reference=Path("ref.nii.gz"), raw_maps={})
        with patch("mrsiprep.workflows.steps.ventricle_reference_mask") as ref, patch(
            "mrsiprep.workflows.steps.build_ventricle_qc_sections", return_value=[]
        ) as build:
            P._step_ventricle_qc(SimpleNamespace(), "01", "01", Path("t1.nii.gz"), mrsi, None)
        ref.assert_not_called()
        build.assert_called_once_with(unittest.mock.ANY, "01", "01", {}, reference_ventricles=None, prior_probability=None)


class StepRegistrationTests(unittest.TestCase):
    def test_threads_mrsi_and_anat_fields_through(self):
        mrsi = SimpleNamespace(reference=Path("ref"), brainmask=Path("mask"))
        anat = SimpleNamespace(registration_t1w=Path("t1"), registration_mask=Path("anat_mask"))
        with patch("mrsiprep.workflows.steps.run_registration_workflow", return_value="reg-result") as reg:
            result = P._step_registration(SimpleNamespace(), "01", "01", mrsi, anat, _debug())
        reg.assert_called_once_with(
            unittest.mock.ANY, "01", "01", Path("ref"), Path("t1"), Path("anat_mask"),
            mrsi_mask=Path("mask"), subject_template=None, debug=unittest.mock.ANY
        )
        self.assertEqual(result, "reg-result")

    def test_passes_through_explicit_subject_template(self):
        mrsi = SimpleNamespace(reference=Path("ref"), brainmask=Path("mask"))
        anat = SimpleNamespace(registration_t1w=Path("t1"), registration_mask=Path("anat_mask"))
        with patch("mrsiprep.workflows.steps.run_registration_workflow") as reg:
            P._step_registration(SimpleNamespace(), "01", "01", mrsi, anat, _debug(), subject_template="tmpl")
        self.assertEqual(reg.call_args.kwargs["subject_template"], "tmpl")


class StepTissueProbmapsTests(unittest.TestCase):
    def test_always_runs_tissue_workflow(self):
        config = SimpleNamespace()
        anat = SimpleNamespace(registration_t1w=Path("t1"), registration_mask=Path("mask"))
        mrsi = SimpleNamespace(reference=Path("ref"))
        registration = SimpleNamespace(mrsi_to_t1=SimpleNamespace(inverse="inv"))
        with patch("mrsiprep.workflows.steps.run_tissue_workflow", return_value="tissue-result") as run_fn:
            result = P._step_tissue_probmaps(config, "01", "01", anat, mrsi, registration, "precomputed", _debug())
        self.assertEqual(result, "tissue-result")
        run_fn.assert_called_once_with(
            config, "01", "01", Path("t1"), Path("mask"), Path("ref"), "inv", precomputed_tissue_t1="precomputed"
        )


class StepPvcTests(unittest.TestCase):
    def _mrsi(self):
        return SimpleNamespace(preproc_maps={"preproc": 1}, reference=Path("ref"), brainmask=Path("mask"))

    def test_no_pvc_flag_skips_correction(self):
        config = SimpleNamespace(no_pvc=True)
        mrsi = self._mrsi()
        with patch("mrsiprep.workflows.steps.create_tissue_4d") as tissue_4d, patch(
            "mrsiprep.workflows.steps.run_pvc"
        ) as pvc:
            corrected, tissue4d = P._step_pvc(config, "01", "01", mrsi, SimpleNamespace(mrsi={}), _debug())
        tissue_4d.assert_not_called()
        pvc.assert_not_called()
        self.assertEqual(corrected, mrsi.preproc_maps)
        self.assertIsNone(tissue4d)

    def test_missing_tissue_raises(self):
        config = SimpleNamespace(no_pvc=False)
        with self.assertRaisesRegex(ValueError, "PVC requires tissue segmentation"):
            P._step_pvc(config, "01", "01", self._mrsi(), None, _debug())

    def test_runs_pvc(self):
        config = SimpleNamespace(no_pvc=False)
        mrsi = self._mrsi()
        tissue = SimpleNamespace(mrsi={"GM": Path("gm")})
        with patch("mrsiprep.workflows.steps.create_tissue_4d", return_value="tissue_4d") as tissue_4d, patch(
            "mrsiprep.workflows.steps.run_pvc", return_value={"corrected": 1}
        ) as pvc:
            corrected, tissue4d = P._step_pvc(config, "01", "01", mrsi, tissue, _debug())
        tissue_4d.assert_called_once_with(config, "01", "01", {"GM": Path("gm")}, Path("ref"))
        pvc.assert_called_once_with(config, "01", "01", {"preproc": 1}, "tissue_4d", Path("mask"), Path("ref"))
        self.assertEqual(corrected, {"corrected": 1})
        self.assertEqual(tissue4d, "tissue_4d")


class StepResamplingTests(unittest.TestCase):
    def _args(self, t1_to_mni):
        anat = SimpleNamespace(registration_t1w=Path("t1"))
        mrsi = SimpleNamespace(reference=Path("ref"), crlb_maps={}, snr_map=None, linewidth_map=None)
        registration = SimpleNamespace(mrsi_to_t1=SimpleNamespace(forward="fwd"), t1_to_mni=t1_to_mni)
        return anat, mrsi, registration

    def test_with_mni_registration_resolves_resolution_and_uses_its_forward_transform(self):
        anat, mrsi, registration = self._args(SimpleNamespace(forward="mni_fwd"))
        config = make_config(["/tmp/bids", "/tmp/out", "participant"])
        config.resolution_for = lambda *a, **k: 2.0
        transformed = {"T1w": {"CrPCr": Path("t1w_map")}, "MNI152NLin2009cAsym": {"CrPCr": Path("mni_map")}}
        config.resolution_for = MagicMock(return_value=2.0)
        with patch("mrsiprep.workflows.steps.transform_mrsi_maps", return_value=transformed) as tmm, patch(
            "mrsiprep.workflows.steps.build_t1w_alignment_sections", return_value=["t1w-qc"]
        ) as t1w_qc, patch(
            "mrsiprep.workflows.steps.build_mni_alignment_sections", return_value=["mni-qc"]
        ) as mni_qc, patch(
            "mrsiprep.workflows.steps.build_mrsi_t1w_sections", return_value=["mrsi-t1w"]
        ) as mrsi_t1w, patch(
            "mrsiprep.workflows.steps.build_mrsi_template_sections", return_value=["mrsi-template"]
        ) as mrsi_template:
            result = P._step_resampling(config, "01", "01", anat, mrsi, registration, {"CrPCr": Path("orig")}, Path("raw_t1"), _debug())
        config.resolution_for.assert_called_once_with("MNI152NLin2009cAsym", Path("t1"), Path("ref"))
        self.assertEqual(tmm.call_args.args[5], "mni_fwd")
        t1w_qc.assert_called_once_with(
            config,
            "01",
            "01",
            Path("raw_t1"),
            Path("t1w_map"),
            orig_ref_map_path=Path("orig"),
            mrsi_to_t1_transforms="fwd",
        )
        mni_qc.assert_called_once_with(
            config,
            "01",
            "01",
            Path("mni_map"),
            mni_resolution=2.0,
            t1_to_mni_transforms="mni_fwd",
        )
        mrsi_t1w.assert_called_once_with(config, "01", "01", Path("raw_t1"), {"CrPCr": Path("t1w_map")})
        mrsi_template.assert_called_once_with(config, "01", "01", 2.0, {"CrPCr": Path("mni_map")})
        self.assertEqual(result, (transformed, ["t1w-qc"], ["mni-qc"], ["mrsi-t1w"], ["mrsi-template"]))

    def test_without_mni_registration_skips_resolution_lookup(self):
        anat, mrsi, registration = self._args(None)
        config = make_config(["/tmp/bids", "/tmp/out", "participant"])
        config.resolution_for = lambda *a, **k: 2.0
        transformed = {"T1w": {}, "MNI152NLin2009cAsym": {}}
        config.resolution_for = MagicMock(return_value=2.0)
        with patch("mrsiprep.workflows.steps.transform_mrsi_maps", return_value=transformed) as tmm, patch(
            "mrsiprep.workflows.steps.build_t1w_alignment_sections"), patch(
            "mrsiprep.workflows.steps.build_mni_alignment_sections"
        ) as mni_qc, patch("mrsiprep.workflows.steps.build_mrsi_t1w_sections"), patch(
            "mrsiprep.workflows.steps.build_mrsi_template_sections"
        ):
            P._step_resampling(config, "01", "01", anat, mrsi, registration, {}, Path("raw_t1"), _debug())
        config.resolution_for.assert_not_called()
        self.assertIsNone(tmm.call_args.args[5])  # no t1_to_mni forward transform
        self.assertIsNone(mni_qc.call_args.kwargs["mni_resolution"])
        self.assertIsNone(mni_qc.call_args.kwargs["t1_to_mni_transforms"])


class StepLeakageQcTests(unittest.TestCase):
    def test_delegates_to_write_signal_leakage_qc(self):
        anat = SimpleNamespace(registration_mask=Path("mask"))
        with patch("mrsiprep.workflows.steps.write_signal_leakage_qc", return_value="leakage-qc") as fn:
            result = P._step_leakage_qc(SimpleNamespace(), "01", "01", anat, {"T1w": {}}, _debug())
        fn.assert_called_once_with(unittest.mock.ANY, "01", "01", {"T1w": {}}, Path("mask"))
        self.assertEqual(result, "leakage-qc")


class StepSynthsegParcellationQcTests(unittest.TestCase):
    def _mrsi_reference(self):
        return SimpleNamespace(reference=Path("ref"), brainmask=Path("mask"), crlb_maps={})

    def _mrsi_quality(self):
        return SimpleNamespace(qcmasks={})

    def test_with_t1_to_mni_forward_passed_to_figures(self):
        registration = SimpleNamespace(mrsi_to_t1=SimpleNamespace(inverse="inv"), t1_to_mni=SimpleNamespace(forward="mni_fwd"))
        parcels = SimpleNamespace(atlas_t1="atlas_t1", atlas_mrsi="atlas_mrsi")
        with patch("mrsiprep.workflows.steps.run_synthseg_parcellation", return_value=parcels), patch(
            "mrsiprep.workflows.steps.write_parcel_qc", return_value="parcel-qc"
        ), patch("mrsiprep.workflows.steps.write_parcel_qc_figures") as figures:
            result = P._step_synthseg_parcellation_qc(
                SimpleNamespace(), "01", "01", Path("raw_t1"), self._mrsi_reference(), self._mrsi_quality(), registration, _debug()
            )
        self.assertEqual(figures.call_args.kwargs["t1_to_mni"], "mni_fwd")
        self.assertEqual(result, (parcels, "parcel-qc"))

    def test_without_t1_to_mni_passes_none_to_figures(self):
        registration = SimpleNamespace(mrsi_to_t1=SimpleNamespace(inverse="inv"), t1_to_mni=None)
        parcels = SimpleNamespace(atlas_t1="atlas_t1", atlas_mrsi="atlas_mrsi")
        with patch("mrsiprep.workflows.steps.run_synthseg_parcellation", return_value=parcels), patch(
            "mrsiprep.workflows.steps.write_parcel_qc", return_value="parcel-qc"
        ), patch("mrsiprep.workflows.steps.write_parcel_qc_figures") as figures:
            P._step_synthseg_parcellation_qc(
                SimpleNamespace(), "01", "01", Path("raw_t1"), self._mrsi_reference(), self._mrsi_quality(), registration, _debug()
            )
        self.assertIsNone(figures.call_args.kwargs["t1_to_mni"])

    def _mrsi_reference_with_crlb(self, metabolites):
        return SimpleNamespace(
            reference=Path("ref"), brainmask=Path("mask"),
            crlb_maps={met: Path(f"crlb-{met}.nii.gz") for met in metabolites},
        )

    def test_extracts_mni_space_crlb_maps_from_transformed(self):
        """The MNI-space CRLB maps already written by resampling are reused,
        not resampled a second time."""
        registration = SimpleNamespace(mrsi_to_t1=SimpleNamespace(inverse="inv"), t1_to_mni=SimpleNamespace(forward="fwd"))
        parcels = SimpleNamespace(atlas_t1="atlas_t1", atlas_mrsi="atlas_mrsi")
        transformed = {
            "MNI152NLin2009cAsym": {
                "signal": Path("sig.nii.gz"),
                "crlb-CrPCr": Path("mni_crlb_crpcr.nii.gz"),
                "crlb-GluGln": Path("mni_crlb_glugln.nii.gz"),
            }
        }
        with patch("mrsiprep.workflows.steps.run_synthseg_parcellation", return_value=parcels), patch(
            "mrsiprep.workflows.steps.write_parcel_qc", return_value="parcel-qc"
        ), patch("mrsiprep.workflows.steps.write_parcel_qc_figures") as figures:
            P._step_synthseg_parcellation_qc(
                SimpleNamespace(), "01", "01", Path("raw_t1"), self._mrsi_reference_with_crlb(["CrPCr", "GluGln"]),
                self._mrsi_quality(), registration, _debug(), transformed=transformed,
            )
        self.assertEqual(
            figures.call_args.kwargs["crlb_maps"],
            {"CrPCr": Path("mni_crlb_crpcr.nii.gz"), "GluGln": Path("mni_crlb_glugln.nii.gz")},
        )

    def test_ignores_crlb_entries_for_metabolites_not_in_this_recording(self):
        """transformed can carry a superset (e.g. a stale cache entry); only
        metabolites this recording actually has crlb_maps for are kept."""
        registration = SimpleNamespace(mrsi_to_t1=SimpleNamespace(inverse="inv"), t1_to_mni=SimpleNamespace(forward="fwd"))
        parcels = SimpleNamespace(atlas_t1="atlas_t1", atlas_mrsi="atlas_mrsi")
        transformed = {
            "MNI152NLin2009cAsym": {"crlb-CrPCr": Path("crpcr.nii.gz"), "crlb-Stale": Path("stale.nii.gz")}
        }
        with patch("mrsiprep.workflows.steps.run_synthseg_parcellation", return_value=parcels), patch(
            "mrsiprep.workflows.steps.write_parcel_qc", return_value="parcel-qc"
        ), patch("mrsiprep.workflows.steps.write_parcel_qc_figures") as figures:
            P._step_synthseg_parcellation_qc(
                SimpleNamespace(), "01", "01", Path("raw_t1"), self._mrsi_reference_with_crlb(["CrPCr"]),
                self._mrsi_quality(), registration, _debug(), transformed=transformed,
            )
        self.assertEqual(figures.call_args.kwargs["crlb_maps"], {"CrPCr": Path("crpcr.nii.gz")})

    def test_passes_none_when_transformed_has_no_mni_space(self):
        """No template output requested: figures skips the CRLB panel rather
        than resample for a space nothing else in the run produced."""
        registration = SimpleNamespace(mrsi_to_t1=SimpleNamespace(inverse="inv"), t1_to_mni=None)
        parcels = SimpleNamespace(atlas_t1="atlas_t1", atlas_mrsi="atlas_mrsi")
        with patch("mrsiprep.workflows.steps.run_synthseg_parcellation", return_value=parcels), patch(
            "mrsiprep.workflows.steps.write_parcel_qc", return_value="parcel-qc"
        ), patch("mrsiprep.workflows.steps.write_parcel_qc_figures") as figures:
            P._step_synthseg_parcellation_qc(
                SimpleNamespace(), "01", "01", Path("raw_t1"), self._mrsi_reference_with_crlb(["CrPCr"]),
                self._mrsi_quality(), registration, _debug(), transformed=None,
            )
        self.assertIsNone(figures.call_args.kwargs["crlb_maps"])


def _parcels(atlas_name="atlasA", scale=None, grow=None):
    """Minimal stand-in exposing the fields _step_* reads."""
    return ParcellationResult(
        atlas_mrsi=Path("atlas_mrsi"), labels="labels", atlas_t1="final",
        atlas_name=atlas_name, scale=scale, grow=grow,
    )


class StepParcellationTests(unittest.TestCase):
    def test_synthseg_returns_preliminary_parcels_as_a_single_entry_list(self):
        config = SimpleNamespace(parcellation_mode="synthseg")
        preliminary = SimpleNamespace(atlas_t1="preliminary")
        with patch("mrsiprep.workflows.steps.run_parcellation_workflow") as run_fn, patch(
            "mrsiprep.workflows.steps.build_parcellation_qc_sections"
        ) as qc_fn:
            parcels, qc = P._step_parcellation(config, "01", "01", Path("raw_t1"), SimpleNamespace(reference="ref"), SimpleNamespace(registration_t1w="t1"), object(), preliminary, _debug())
        run_fn.assert_not_called()
        qc_fn.assert_not_called()
        # Always a list, so every downstream step sees one shape.
        self.assertEqual(parcels, [preliminary])
        self.assertIsNone(qc)

    def test_chimera_and_atlas_run_full_parcellation(self):
        for parcellation_mode in ("chimera", "atlas"):
            config = SimpleNamespace(parcellation_mode=parcellation_mode)
            preliminary = SimpleNamespace(atlas_t1="preliminary")
            final = _parcels()
            with patch("mrsiprep.workflows.steps.run_parcellation_workflow", return_value=[final]) as run_fn, patch(
                "mrsiprep.workflows.steps.build_parcellation_qc_sections", return_value=[("qc", "body")]
            ) as qc_fn:
                parcels, qc = P._step_parcellation(
                    config, "01", "01", Path("raw_t1"), SimpleNamespace(reference="ref"), SimpleNamespace(registration_t1w="t1"), "registration", preliminary, _debug()
                )
            run_fn.assert_called_once_with(config, "01", "01", "ref", "registration", raw_t1=Path("raw_t1"), t1_reference="t1")
            qc_fn.assert_called_once_with(config, "01", "01", Path("raw_t1"), "final", "labels")
            self.assertEqual(parcels, [final], msg=parcellation_mode)
            # Single parcellation: headings are left untouched.
            self.assertEqual(qc, [("qc", "body")], msg=parcellation_mode)

    def test_multiple_parcellations_prefix_their_qc_headings(self):
        config = SimpleNamespace(parcellation_mode="chimera")
        first, second = _parcels("chimeraA", "scale1"), _parcels("chimeraB", "scale3")
        with patch("mrsiprep.workflows.steps.run_parcellation_workflow", return_value=[first, second]), patch(
            "mrsiprep.workflows.steps.build_parcellation_qc_sections", return_value=[("Overview", "body")]
        ):
            _, qc = P._step_parcellation(
                config, "01", "01", Path("raw_t1"), SimpleNamespace(reference="ref"), SimpleNamespace(registration_t1w="t1"), "registration", SimpleNamespace(), _debug()
            )
        self.assertEqual(
            [heading for heading, _ in qc],
            ["chimeraA-scale1: Overview", "chimeraB-scale3: Overview"],
        )


class StepRegionalExtractionTests(unittest.TestCase):
    def _mrsi_reference(self):
        return SimpleNamespace(snr_map=None, linewidth_map=None, crlb_maps={})

    def _mrsi_quality(self):
        return SimpleNamespace(qcmasks={})

    def test_with_tissue_passes_tissue_fractions(self):
        config = SimpleNamespace()
        tissue = SimpleNamespace(mrsi={"GM": Path("gm")})
        with patch("mrsiprep.workflows.steps.extract_regional_metabolites", return_value="regional") as extract:
            regional = P._step_regional_extraction(
                config, "01", "01", {}, [_parcels()], self._mrsi_reference(), self._mrsi_quality(), tissue, _debug()
            )
        self.assertEqual(extract.call_args.args[-1], {"GM": Path("gm")})
        self.assertEqual(regional, {"atlasA": "regional"})

    def test_without_tissue_passes_empty_dict(self):
        config = SimpleNamespace()
        with patch("mrsiprep.workflows.steps.extract_regional_metabolites", return_value="regional") as extract:
            P._step_regional_extraction(
                config, "01", "01", {}, [_parcels()], self._mrsi_reference(), self._mrsi_quality(), None, _debug()
            )
        self.assertEqual(extract.call_args.args[-1], {})

    def test_runs_once_per_parcellation_keyed_by_id(self):
        config = SimpleNamespace()
        parcels = [_parcels("chimeraA", "scale1"), _parcels("chimeraB", "scale3")]
        with patch(
            "mrsiprep.workflows.steps.extract_regional_metabolites", side_effect=["first", "second"]
        ) as extract:
            regional = P._step_regional_extraction(
                config, "01", "01", {}, parcels, self._mrsi_reference(), self._mrsi_quality(), None, _debug()
            )
        self.assertEqual(extract.call_count, 2)
        self.assertEqual(regional, {"chimeraA-scale1": "first", "chimeraB-scale3": "second"})


class StepConnectivityTests(unittest.TestCase):
    def test_runs_unconditionally_even_without_write_connectivity(self):
        # Profile estimation always runs; only the matrix itself (inside
        # run_connectivity_workflow) is gated on write_connectivity, so this
        # step must call run_connectivity_workflow regardless.
        config = SimpleNamespace(write_connectivity=False)
        mrsi = SimpleNamespace(crlb_maps={}, brainmask=Path("mask"))
        with patch("mrsiprep.workflows.steps.run_connectivity_workflow", return_value={}) as run_fn, patch(
            "mrsiprep.workflows.steps.build_connectivity_qc_sections", return_value=["conn-qc"]
        ) as qc_fn:
            connectivity, qc = P._step_connectivity(
                config, "01", "01", {"atlasA": "regional"}, [_parcels()], {}, mrsi, None, _debug()
            )
        run_fn.assert_called_once()
        qc_fn.assert_called_once()
        self.assertEqual(connectivity, {"atlasA": {}})
        self.assertEqual(qc, ["conn-qc"])

    def test_with_tissue_passes_gm_fraction_path(self):
        config = SimpleNamespace(write_connectivity=True)
        mrsi = SimpleNamespace(crlb_maps={}, brainmask=Path("mask"))
        tissue = SimpleNamespace(mrsi={"GM": Path("gm")})
        with patch(
            "mrsiprep.workflows.steps.run_connectivity_workflow", return_value={"matrix_tsv": Path("matrix.tsv")}
        ) as run_fn, patch("mrsiprep.workflows.steps.build_connectivity_qc_sections", return_value=["conn-qc"]) as qc_fn:
            connectivity, qc = P._step_connectivity(
                config, "01", "01", {"atlasA": "regional"}, [_parcels()], {}, mrsi, tissue, _debug()
            )
        self.assertEqual(run_fn.call_args.kwargs["gm_fraction_path"], Path("gm"))
        qc_fn.assert_called_once_with(config, "01", "01", Path("matrix.tsv"))
        self.assertEqual(connectivity, {"atlasA": {"matrix_tsv": Path("matrix.tsv")}})
        self.assertEqual(qc, ["conn-qc"])

    def test_without_tissue_passes_none_gm_fraction_path(self):
        config = SimpleNamespace(write_connectivity=False)
        mrsi = SimpleNamespace(crlb_maps={}, brainmask=Path("mask"))
        with patch("mrsiprep.workflows.steps.run_connectivity_workflow", return_value={}) as run_fn, patch(
            "mrsiprep.workflows.steps.build_connectivity_qc_sections"
        ):
            P._step_connectivity(config, "01", "01", {"atlasA": "regional"}, [_parcels()], {}, mrsi, None, _debug())
        self.assertIsNone(run_fn.call_args.kwargs["gm_fraction_path"])

    def test_each_parcellation_gets_its_own_profiles_and_regional_table(self):
        config = SimpleNamespace(write_connectivity=False)
        mrsi = SimpleNamespace(crlb_maps={}, brainmask=Path("mask"))
        parcels = [_parcels("chimeraA", "scale1"), _parcels("chimeraB", "scale3")]
        regional = {"chimeraA-scale1": "tableA", "chimeraB-scale3": "tableB"}
        with patch(
            "mrsiprep.workflows.steps.run_connectivity_workflow", side_effect=[{"profiles": "a"}, {"profiles": "b"}]
        ) as run_fn, patch("mrsiprep.workflows.steps.build_connectivity_qc_sections", return_value=[]):
            connectivity, _ = P._step_connectivity(config, "01", "01", regional, parcels, {}, mrsi, None, _debug())
        self.assertEqual(connectivity, {"chimeraA-scale1": {"profiles": "a"}, "chimeraB-scale3": {"profiles": "b"}})
        # Each call receives that parcellation's own regional table.
        self.assertEqual([call.args[3] for call in run_fn.call_args_list], ["tableA", "tableB"])


class StepMetprofilesTests(unittest.TestCase):
    def test_exports_metprofiles_unconditionally(self):
        config = SimpleNamespace()
        mrsi = SimpleNamespace(water_map=Path("water"))
        anat = SimpleNamespace(registration_mask=Path("mask"))
        parcels = _parcels()
        with patch("mrsiprep.workflows.steps.export_metprofile_npz", return_value="npz-path") as fn:
            result = P._step_metprofiles(
                config, "01", "01", {"corrected": 1}, mrsi, [parcels], {"atlasA": "regional"}, anat
            )
        fn.assert_called_once_with(config, "01", "01", {"corrected": 1}, Path("water"), parcels, "regional", Path("mask"))
        self.assertEqual(result, {"atlasA": "npz-path"})

    def test_exports_one_npz_per_parcellation(self):
        config = SimpleNamespace()
        mrsi = SimpleNamespace(water_map=Path("water"))
        anat = SimpleNamespace(registration_mask=Path("mask"))
        parcels = [_parcels("chimeraA", "scale1"), _parcels("chimeraB", "scale3")]
        regional = {"chimeraA-scale1": "tableA", "chimeraB-scale3": "tableB"}
        with patch("mrsiprep.workflows.steps.export_metprofile_npz", side_effect=["a", "b"]) as fn:
            result = P._step_metprofiles(config, "01", "01", {}, mrsi, parcels, regional, anat)
        self.assertEqual(fn.call_count, 2)
        self.assertEqual(result, {"chimeraA-scale1": "a", "chimeraB-scale3": "b"})


class StepReportsTests(unittest.TestCase):
    def test_stores_report_under_outputs(self):
        outputs = {"t1w": "x"}
        with patch("mrsiprep.workflows.steps.run_reports_workflow", return_value="report.html") as fn:
            result = P._step_reports(SimpleNamespace(), "01", "01", outputs, ["qc"], _debug())
        fn.assert_called_once_with(unittest.mock.ANY, "01", "01", outputs, ["qc"])
        self.assertEqual(result["report"], "report.html")
        self.assertEqual(result["t1w"], "x")


if __name__ == "__main__":
    unittest.main()
