import unittest

from motedeck import audio_output


class ResolveSelectedEndpointTests(unittest.TestCase):
    def test_saved_linux_virtual_microphone_name_resolves_to_the_same_endpoint(self):
        previous_name = "ClickPilot Virtual Microphone"
        endpoint = audio_output.AudioEndpoint("ButtonPoint Virtual Microphone", "PipeWire-PulseAudio")
        unrelated = audio_output.AudioEndpoint(endpoint.name, "Windows WASAPI")

        for host_api in (None, endpoint.host_api):
            with self.subTest(host_api=host_api):
                self.assertEqual(
                    audio_output.resolve_selected_endpoint([unrelated, endpoint], previous_name, host_api),
                    endpoint,
                )
        with self.assertRaises(audio_output.AudioOutputUnavailableError):
            audio_output.resolve_selected_endpoint([unrelated], previous_name)

    def setUp(self):
        self.endpoints = [
            audio_output.AudioEndpoint(name="Speakers (Realtek)", host_api="Windows WASAPI"),
            audio_output.AudioEndpoint(name="CABLE Input (VB-Audio Virtual Cable)", host_api="Windows WASAPI"),
        ]

    def test_raises_when_nothing_selected(self):
        with self.assertRaises(audio_output.AudioOutputUnavailableError):
            audio_output.resolve_selected_endpoint(self.endpoints, None)

    def test_raises_when_selected_name_is_empty_string(self):
        with self.assertRaises(audio_output.AudioOutputUnavailableError):
            audio_output.resolve_selected_endpoint(self.endpoints, "")

    def test_raises_when_selected_endpoint_missing(self):
        with self.assertRaises(audio_output.AudioOutputUnavailableError):
            audio_output.resolve_selected_endpoint(self.endpoints, "Nonexistent Device")

    def test_returns_matching_endpoint(self):
        endpoint = audio_output.resolve_selected_endpoint(
            self.endpoints, "CABLE Input (VB-Audio Virtual Cable)"
        )
        self.assertEqual(endpoint.name, "CABLE Input (VB-Audio Virtual Cable)")

    def test_never_falls_back_to_first_endpoint_when_name_does_not_match(self):
        with self.assertRaises(audio_output.AudioOutputUnavailableError):
            audio_output.resolve_selected_endpoint(self.endpoints, "typo'd name")

    def test_empty_endpoint_list_fails_closed(self):
        with self.assertRaises(audio_output.AudioOutputUnavailableError):
            audio_output.resolve_selected_endpoint([], "Speakers (Realtek)")


class HostApiDisambiguationTests(unittest.TestCase):
    """Fixed after XRBM-014 review RETRY P2 #1: a bare display name is not
    always unique across PortAudio host APIs (the same physical device can
    appear once under WASAPI and once under MME); host_api disambiguates.
    """

    def setUp(self):
        self.endpoints = [
            audio_output.AudioEndpoint(name="Speakers", host_api="Windows WASAPI"),
            audio_output.AudioEndpoint(name="Speakers", host_api="MME"),
            audio_output.AudioEndpoint(name="Unique Device", host_api="Windows WASAPI"),
        ]

    def test_name_without_host_api_prefers_wasapi(self):
        endpoint = audio_output.resolve_selected_endpoint(self.endpoints, "Speakers")
        self.assertEqual(endpoint.host_api, "Windows WASAPI")

    def test_ambiguous_name_with_host_api_resolves_the_right_one(self):
        endpoint = audio_output.resolve_selected_endpoint(self.endpoints, "Speakers", "MME")
        self.assertEqual(endpoint.host_api, "MME")

    def test_saved_host_api_no_longer_present_fails_closed(self):
        with self.assertRaises(audio_output.AudioOutputUnavailableError):
            audio_output.resolve_selected_endpoint(self.endpoints, "Speakers", "ASIO")

    def test_unique_name_without_saved_host_api_still_resolves(self):
        endpoint = audio_output.resolve_selected_endpoint(self.endpoints, "Unique Device")
        self.assertEqual(endpoint.name, "Unique Device")

    def test_unique_name_with_host_api_also_resolves(self):
        endpoint = audio_output.resolve_selected_endpoint(
            self.endpoints, "Unique Device", "Windows WASAPI"
        )
        self.assertEqual(endpoint.host_api, "Windows WASAPI")

    def test_directsound_is_used_when_wasapi_is_absent(self):
        endpoints = [
            audio_output.AudioEndpoint(name="CABLE Input", host_api="MME"),
            audio_output.AudioEndpoint(
                name="CABLE Input", host_api="Windows DirectSound"
            ),
        ]
        endpoint = audio_output.resolve_selected_endpoint(endpoints, "CABLE Input")
        self.assertEqual(endpoint.host_api, "Windows DirectSound")

    def test_wdm_ks_is_rejected_even_when_explicitly_saved(self):
        endpoints = [
            audio_output.AudioEndpoint(
                name="Output (VB-Audio Point)", host_api="Windows WDM-KS"
            )
        ]
        with self.assertRaises(audio_output.AudioOutputUnavailableError) as ctx:
            audio_output.resolve_selected_endpoint(
                endpoints, "Output (VB-Audio Point)", "Windows WDM-KS"
            )
        self.assertIn("WDM-KS", str(ctx.exception))

    def test_same_rank_duplicate_still_fails_closed(self):
        endpoints = [
            audio_output.AudioEndpoint(name="Speakers", host_api="Windows WASAPI"),
            audio_output.AudioEndpoint(name="Speakers", host_api="Windows WASAPI"),
        ]
        with self.assertRaises(audio_output.AudioOutputUnavailableError):
            audio_output.resolve_selected_endpoint(endpoints, "Speakers")


class CableEndpointMatchingTests(unittest.TestCase):
    """XRBM-031 In-scope item 11: matching must tolerate host-API/driver
    decoration Windows commonly appends, without treating an arbitrary
    similarly-named device as VB-CABLE's own endpoint.
    """

    def test_exact_name_matches(self):
        self.assertTrue(audio_output.is_cable_input_endpoint("CABLE Input"))
        self.assertTrue(audio_output.is_cable_output_endpoint("CABLE Output"))

    def test_host_api_decorated_name_matches(self):
        self.assertTrue(
            audio_output.is_cable_input_endpoint("CABLE Input (VB-Audio Virtual Cable)")
        )
        self.assertTrue(
            audio_output.is_cable_output_endpoint("CABLE Output (VB-Audio Virtual Cable)")
        )

    def test_leading_trailing_whitespace_is_tolerated(self):
        self.assertTrue(audio_output.is_cable_input_endpoint("  CABLE Input  "))

    def test_similarly_named_unrelated_device_does_not_match(self):
        self.assertFalse(audio_output.is_cable_input_endpoint("CABLE Input Splitter Pro"))
        self.assertFalse(audio_output.is_cable_input_endpoint("My CABLE Input"))
        self.assertFalse(audio_output.is_cable_input_endpoint("CABLE Output"))

    def test_unrelated_device_name_does_not_match_either_endpoint(self):
        self.assertFalse(audio_output.is_cable_input_endpoint("Speakers (Realtek)"))
        self.assertFalse(audio_output.is_cable_output_endpoint("Speakers (Realtek)"))

    def test_unclosed_decoration_does_not_match(self):
        # A name that merely starts with the decorated prefix but never
        # closes the parenthesis is not a real host-API decoration.
        self.assertFalse(audio_output.is_cable_input_endpoint("CABLE Input (unterminated"))

    def test_cable_render_matching_accepts_the_16ch_variant(self):
        """VB-CABLE's 16-channel cable is the same render side under another
        name; selecting it must not be treated as a non-CABLE device."""

        self.assertTrue(audio_output.is_cable_16ch_input_endpoint("CABLE In 16ch"))
        self.assertTrue(
            audio_output.is_cable_16ch_input_endpoint(
                "CABLE In 16ch (VB-Audio Virtual Cable)"
            )
        )
        self.assertTrue(
            audio_output.is_cable_render_endpoint(
                "CABLE In 16ch (VB-Audio Virtual Cable)"
            )
        )
        self.assertTrue(
            audio_output.is_cable_render_endpoint("CABLE Input (VB-Audio Virtual Cable)")
        )
        self.assertFalse(audio_output.is_cable_render_endpoint("CABLE Output"))
        self.assertFalse(audio_output.is_cable_render_endpoint("Speakers (Realtek)"))
        self.assertFalse(audio_output.is_cable_16ch_input_endpoint("CABLE In 16ch Pro"))


@__import__("unittest.mock", fromlist=["patch"]).patch("sys.platform", "win32")
class EnumerateEndpointsWithoutSounddeviceTests(unittest.TestCase):
    """Both enumerate_output_endpoints() and enumerate_input_endpoints() must
    fail closed (never raise ImportError) when 'sounddevice' is not
    installed - this test suite's own environment has no guarantee either
    way, so it only asserts the failure mode is the documented one when the
    optional dependency truly is absent, by simulating the ImportError via
    sys.modules injection instead of depending on the host environment.
    """

    def test_enumerate_output_endpoints_raises_documented_error_without_sounddevice(self):
        import sys
        import unittest.mock as mock

        with mock.patch.dict(sys.modules, {"sounddevice": None}):
            with self.assertRaises(audio_output.AudioOutputUnavailableError):
                audio_output.enumerate_output_endpoints()

    def test_enumerate_input_endpoints_raises_documented_error_without_sounddevice(self):
        import sys
        import unittest.mock as mock

        with mock.patch.dict(sys.modules, {"sounddevice": None}):
            with self.assertRaises(audio_output.AudioOutputUnavailableError):
                audio_output.enumerate_input_endpoints()


@__import__("unittest.mock", fromlist=["patch"]).patch("sys.platform", "win32")
class EnumerateEndpointsNativeLibraryMissingTests(unittest.TestCase):
    def test_native_library_load_error_uses_documented_failure_for_both_directions(self):
        import sys
        from unittest import mock

        cause = OSError("PortAudio library not found")

        class MissingPortAudio:
            def find_spec(self, fullname, path=None, target=None):
                if fullname == "sounddevice":
                    raise cause
                return None

        # The import finder also runs when Cython imports via the CPython API.
        for enumerate_devices in (audio_output.enumerate_output_endpoints,
                                  audio_output.enumerate_input_endpoints):
            with self.subTest(direction=enumerate_devices.__name__):
                with mock.patch.dict(sys.modules), mock.patch.object(
                    sys, "meta_path", [MissingPortAudio(), *sys.meta_path]
                ):
                    sys.modules.pop("sounddevice", None)
                    with self.assertRaises(audio_output.AudioOutputUnavailableError) as caught:
                        enumerate_devices()
                self.assertIs(caught.exception.__cause__, cause)


@__import__("unittest.mock", fromlist=["patch"]).patch("sys.platform", "win32")
class EnumerateEndpointsUnexpectedFailureTests(unittest.TestCase):
    """XRBM-031 RETRY 1 item 2: a real PortAudio/sounddevice failure other
    than a missing package (e.g. a raw ``PortAudioError`` from
    ``query_hostapis()``/``query_devices()``) must still fail closed as the
    documented ``AudioOutputUnavailableError`` - never propagate as some
    other exception type a caller/diagnostics check does not already
    catch - and the resulting message must never echo the raw exception
    text (which could embed a real device name/path).
    """

    def _install_fake_sounddevice(self, *, query_hostapis=None, query_devices=None):
        import sys
        import types
        import unittest.mock as mock

        fake_sd = types.ModuleType("sounddevice")
        fake_sd.query_hostapis = query_hostapis or (lambda: [{"name": "Windows WASAPI"}])
        fake_sd.query_devices = query_devices or (lambda: [])
        return mock.patch.dict(sys.modules, {"sounddevice": fake_sd})

    def test_query_hostapis_failure_becomes_audio_output_unavailable_error(self):
        def _raise():
            raise RuntimeError("PortAudioError: Device unavailable [Errno -9999] Host API 'Realtek Mic (纪凯的电脑)' not found")

        with self._install_fake_sounddevice(query_hostapis=_raise):
            with self.assertRaises(audio_output.AudioOutputUnavailableError) as ctx:
                audio_output.enumerate_output_endpoints()
        self.assertNotIn("纪凯的电脑", str(ctx.exception))
        self.assertNotIn("PortAudioError", str(ctx.exception))

    def test_query_devices_failure_becomes_audio_output_unavailable_error(self):
        def _raise():
            raise OSError("device enumeration failed for \\\\?\\device\\path")

        with self._install_fake_sounddevice(query_devices=_raise):
            with self.assertRaises(audio_output.AudioOutputUnavailableError) as ctx:
                audio_output.enumerate_input_endpoints()
        self.assertNotIn("\\\\?\\device\\path", str(ctx.exception))

    def test_malformed_device_entry_still_fails_closed(self):
        import types

        def _devices():
            return [types.SimpleNamespace()]  # no .get()/subscript support - malformed shape

        with self._install_fake_sounddevice(query_devices=_devices):
            with self.assertRaises(audio_output.AudioOutputUnavailableError):
                audio_output.enumerate_output_endpoints()


@__import__("unittest.mock", fromlist=["patch"]).patch("sys.platform", "win32")
class EnumerateInputEndpointsFilteringTests(unittest.TestCase):
    """enumerate_input_endpoints() must filter on max_input_channels, not
    max_output_channels (the field enumerate_output_endpoints() uses) - a
    fake sounddevice module proves the two functions read different fields
    without needing a real audio device.
    """

    def test_filters_by_input_channels_not_output_channels(self):
        import sys
        import types
        import unittest.mock as mock

        fake_sd = types.ModuleType("sounddevice")
        fake_sd.query_hostapis = lambda: [{"name": "Windows WASAPI"}]
        fake_sd.query_devices = lambda: [
            {"name": "CABLE Output (VB-Audio Virtual Cable)", "hostapi": 0,
             "max_input_channels": 2, "max_output_channels": 0},
            {"name": "CABLE Input (VB-Audio Virtual Cable)", "hostapi": 0,
             "max_input_channels": 0, "max_output_channels": 2},
        ]
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd}):
            endpoints = audio_output.enumerate_input_endpoints()
        self.assertEqual(len(endpoints), 1)
        self.assertTrue(audio_output.is_cable_output_endpoint(endpoints[0].name))

    def test_output_enumeration_still_filters_by_output_channels(self):
        import sys
        import types
        import unittest.mock as mock

        fake_sd = types.ModuleType("sounddevice")
        fake_sd.query_hostapis = lambda: [{"name": "Windows WASAPI"}]
        fake_sd.query_devices = lambda: [
            {"name": "CABLE Output (VB-Audio Virtual Cable)", "hostapi": 0,
             "max_input_channels": 2, "max_output_channels": 0},
            {"name": "CABLE Input (VB-Audio Virtual Cable)", "hostapi": 0,
             "max_input_channels": 0, "max_output_channels": 2},
        ]
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd}):
            endpoints = audio_output.enumerate_output_endpoints()
        self.assertEqual(len(endpoints), 1)
        self.assertTrue(audio_output.is_cable_input_endpoint(endpoints[0].name))

    def test_output_enumeration_excludes_wdm_ks_blocking_backend(self):
        import sys
        import types
        import unittest.mock as mock

        fake_sd = types.ModuleType("sounddevice")
        fake_sd.query_hostapis = lambda: [
            {"name": "Windows WDM-KS"},
            {"name": "Windows WASAPI"},
        ]
        fake_sd.query_devices = lambda: [
            {
                "name": "Output (VB-Audio Point)",
                "hostapi": 0,
                "max_input_channels": 0,
                "max_output_channels": 2,
            },
            {
                "name": "CABLE Input",
                "hostapi": 1,
                "max_input_channels": 0,
                "max_output_channels": 2,
            },
        ]
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd}):
            endpoints = audio_output.enumerate_output_endpoints()
        self.assertEqual(
            endpoints,
            [audio_output.AudioEndpoint("CABLE Input", "Windows WASAPI")],
        )


class DjiMic2EndpointIdentityTests(unittest.TestCase):
    def test_matches_windows_hands_free_and_plain_product_names(self):
        self.assertTrue(
            audio_output.is_dji_mic_2_input_endpoint("DJI-MIC2-ABCDEF Hands-Free")
        )
        self.assertTrue(audio_output.is_dji_mic_2_input_endpoint("DJI Mic 2"))
        self.assertTrue(audio_output.is_dji_mic_2_input_endpoint("DJI Mic2 (Bluetooth)"))
        self.assertTrue(
            audio_output.is_dji_mic_2_input_endpoint(
                "Microphone (DJI-MIC2-ABCDEF Hands-Free)"
            )
        )
        self.assertTrue(
            audio_output.is_dji_mic_2_input_endpoint(
                "\u9ea6\u514b\u98ce (@System32\\drivers\\bthhfenum.sys;(DJI-MIC2-ABCDEF))"
            )
        )

    def test_rejects_lookalikes_and_other_microphones(self):
        self.assertFalse(audio_output.is_dji_mic_2_input_endpoint("DJI-MIC20"))
        self.assertFalse(
            audio_output.is_dji_mic_2_input_endpoint("Recorder for DJI-MIC20 Hands-Free")
        )
        self.assertFalse(audio_output.is_dji_mic_2_input_endpoint("DJI Mic Mini"))
        self.assertFalse(audio_output.is_dji_mic_2_input_endpoint("Microphone Array"))


@__import__("unittest.mock", fromlist=["patch"]).patch("sys.platform", "win32")
class RefreshAudioBackendTests(unittest.TestCase):
    def test_refresh_calls_terminate_then_initialize(self):
        import sys
        import types
        import unittest.mock as mock

        calls = []
        fake_sd = types.ModuleType("sounddevice")
        fake_sd._terminate = lambda: calls.append("terminate")
        fake_sd._initialize = lambda: calls.append("initialize")
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd}):
            self.assertTrue(audio_output.refresh_audio_backend())
        self.assertEqual(calls, ["terminate", "initialize"])

    def test_refresh_returns_false_when_backend_hooks_missing_or_fail(self):
        import sys
        import types
        import unittest.mock as mock

        fake_sd_missing = types.ModuleType("sounddevice")
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd_missing}):
            self.assertFalse(audio_output.refresh_audio_backend())

        fake_sd_error = types.ModuleType("sounddevice")
        fake_sd_error._terminate = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        fake_sd_error._initialize = lambda: None
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd_error}):
            self.assertFalse(audio_output.refresh_audio_backend())


class VoiceAudioSessionRefreshRetryTests(unittest.TestCase):
    def _make_session(self, *, config_dict, sink_factory, logger):
        from motedeck import voice_audio_session

        cleanup_calls = []
        session = voice_audio_session.VoiceAudioSession(
            config=lambda: config_dict,
            logger=logger,
            request_cleanup=lambda: cleanup_calls.append("cleanup"),
            disable_forwarding=lambda: None,
            on_first_frame=lambda: None,
        )
        session.sink_factory = sink_factory
        return session, cleanup_calls

    def test_refreshes_portaudio_and_retries_once_on_stale_endpoint(self):
        import logging
        import unittest.mock as mock

        endpoint = audio_output.AudioEndpoint(
            "CABLE In 16ch (VB-Audio Virtual Cable)", "Windows WASAPI"
        )
        enum_calls = []

        def fake_enumerate():
            enum_calls.append(1)
            return [] if len(enum_calls) == 1 else [endpoint]

        class FakeSink:
            def __init__(self, name, host_api):
                self.owns_stream = False
                self.ready = False
                self.output_sample_rate_hz = 48000
                self.output_channels = 2

            def open(self):
                self.owns_stream = True
                self.ready = True

        logger = logging.getLogger("test.voice_audio_session.retry")
        session, cleanup_calls = self._make_session(
            config_dict={
                "output_endpoint_name": endpoint.name,
                "output_endpoint_host_api": endpoint.host_api,
            },
            sink_factory=FakeSink,
            logger=logger,
        )
        with (
            mock.patch.object(audio_output, "enumerate_output_endpoints", side_effect=fake_enumerate),
            mock.patch.object(audio_output, "refresh_audio_backend", return_value=True) as refresh_mock,
            mock.patch.object(session, "ensure_writer", return_value=True),
        ):
            self.assertTrue(session.open())

        refresh_mock.assert_called_once()
        self.assertEqual(len(enum_calls), 2)
        self.assertEqual(cleanup_calls, [])
        self.assertIsNotNone(session.sink)

    def test_logs_safe_reason_code_when_retry_also_fails(self):
        import logging
        import unittest.mock as mock

        endpoint = audio_output.AudioEndpoint(
            "CABLE In 16ch (VB-Audio Virtual Cable)", "Windows WASAPI"
        )

        class AlwaysFailSink:
            def __init__(self, name, host_api):
                self.owns_stream = False
                self.ready = False

            def open(self):
                raise audio_output.AudioOutputUnavailableError(
                    "open failed", reason_code="stream_open_failed"
                )

        logger = mock.MagicMock(spec=logging.Logger)
        session, _ = self._make_session(
            config_dict={
                "output_endpoint_name": endpoint.name,
                "output_endpoint_host_api": endpoint.host_api,
            },
            sink_factory=AlwaysFailSink,
            logger=logger,
        )
        with (
            mock.patch.object(audio_output, "enumerate_output_endpoints", return_value=[endpoint]),
            mock.patch.object(audio_output, "refresh_audio_backend", return_value=True) as refresh_mock,
        ):
            self.assertFalse(session.open())

        refresh_mock.assert_called_once()
        info_messages = [call.args[0] % call.args[1:] for call in logger.info.call_args_list]
        self.assertTrue(
            any("reason=stream_open_failed" in msg for msg in info_messages),
            msg=f"expected reason=stream_open_failed in {info_messages!r}",
        )

    def test_skips_refresh_when_endpoint_not_selected_or_stream_retained(self):
        import logging
        import unittest.mock as mock

        logger = mock.MagicMock(spec=logging.Logger)
        session, _ = self._make_session(
            config_dict={"output_endpoint_name": "", "output_endpoint_host_api": ""},
            sink_factory=None,
            logger=logger,
        )
        with (
            mock.patch.object(audio_output, "enumerate_output_endpoints", return_value=[]),
            mock.patch.object(audio_output, "refresh_audio_backend", return_value=True) as refresh_mock,
        ):
            self.assertFalse(session.open())
        refresh_mock.assert_not_called()

        endpoint = audio_output.AudioEndpoint("CABLE Input", "Windows WASAPI")

        class RetainedFailSink:
            def __init__(self, name, host_api):
                self.owns_stream = True
                self.ready = False

            def open(self):
                raise audio_output.AudioOutputUnavailableError(
                    "stuck", reason_code="stream_open_failed"
                )

        session2, cleanup_calls = self._make_session(
            config_dict={
                "output_endpoint_name": endpoint.name,
                "output_endpoint_host_api": endpoint.host_api,
            },
            sink_factory=RetainedFailSink,
            logger=logger,
        )
        with (
            mock.patch.object(audio_output, "enumerate_output_endpoints", return_value=[endpoint]),
            mock.patch.object(audio_output, "refresh_audio_backend", return_value=True) as refresh_mock2,
        ):
            self.assertFalse(session2.open())
        refresh_mock2.assert_not_called()
        self.assertEqual(cleanup_calls, ["cleanup"])


if __name__ == "__main__":
    unittest.main()
