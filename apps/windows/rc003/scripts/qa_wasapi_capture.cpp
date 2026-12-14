// Standalone, read-only QA capture client. Does not create a render stream.
#define NOMINMAX
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <ksmedia.h>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <thread>
#include <vector>

namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;
constexpr unsigned Rate = 48000;
constexpr unsigned Seconds = 220;
constexpr size_t PacketLimit = 120000;

template<class T> struct Com {
    T* p{};
    ~Com() { if (p) p->Release(); }
    void** out() { return reinterpret_cast<void**>(&p); }
    T* operator->() const { return p; }
};
struct CoMemory {
    WAVEFORMATEX* p{};
    ~CoMemory() { CoTaskMemFree(p); }
};
struct Failure { const char* stage; HRESULT hr; };
void checked(HRESULT hr, const char* stage) { if (FAILED(hr)) throw Failure{stage, hr}; }
struct Apartment {
    Apartment() { checked(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED), "CoInitializeEx"); }
    ~Apartment() { CoUninitialize(); }
};

int64_t ticks() {
    LARGE_INTEGER n{};
    QueryPerformanceCounter(&n);
    return n.QuadPart;
}

const char* encoding(const WAVEFORMATEX* f) {
    if (f->nSamplesPerSec != Rate || f->nChannels != 2 ||
        f->nBlockAlign != 2 * (f->wBitsPerSample / 8) ||
        f->nAvgBytesPerSec != Rate * f->nBlockAlign) return nullptr;
    DWORD kind = f->wFormatTag;
    if (kind == WAVE_FORMAT_EXTENSIBLE) {
        if (f->cbSize < 22) return nullptr;
        const auto* ext = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(f);
        if (ext->Samples.wValidBitsPerSample != f->wBitsPerSample ||
            (ext->dwChannelMask != 3 && ext->dwChannelMask != 0)) return nullptr;
        if (IsEqualGUID(ext->SubFormat, KSDATAFORMAT_SUBTYPE_PCM)) kind = WAVE_FORMAT_PCM;
        else if (IsEqualGUID(ext->SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT)) kind = WAVE_FORMAT_IEEE_FLOAT;
        else return nullptr;
    }
    if (kind == WAVE_FORMAT_PCM && f->wBitsPerSample == 16) return "int16";
    if (kind == WAVE_FORMAT_IEEE_FLOAT && f->wBitsPerSample == 32) return "float32";
    return nullptr;
}

void bytes(std::ostream& out, const WAVEFORMATEX* f) {
    if (!f) return;
    const auto* b = reinterpret_cast<const unsigned char*>(f);
    for (size_t i = 0; i < sizeof(WAVEFORMATEX) + f->cbSize; ++i)
        out << std::hex << std::setw(2) << std::setfill('0') << unsigned(b[i]);
    out << std::dec;
}

struct Packet {
    uint64_t offset, position, qpc100;
    int64_t readBefore, releaseAfter;
    uint32_t frames, flags;
};

int capture(const wchar_t* id, const fs::path& out, bool probe) {
    Apartment apartment;
    Com<IMMDeviceEnumerator> devices;
    Com<IMMDevice> device;
    Com<IMMEndpoint> endpoint;
    Com<IAudioClient> client;
    Com<IAudioCaptureClient> packets;
    checked(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                             __uuidof(IMMDeviceEnumerator), devices.out()), "enumerator");
    checked(devices->GetDevice(id, &device.p), "GetDevice");
    checked(device->QueryInterface(__uuidof(IMMEndpoint), endpoint.out()), "IMMEndpoint");
    EDataFlow flow{};
    checked(endpoint->GetDataFlow(&flow), "GetDataFlow");
    if (flow != eCapture) throw Failure{"endpoint_direction", E_INVALIDARG};
    LPWSTR readId{};
    checked(device->GetId(&readId), "GetId");
    const bool same = std::wstring(readId) == id;
    CoTaskMemFree(readId);
    if (!same) throw Failure{"endpoint_id", E_INVALIDARG};
    checked(device->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, client.out()), "Activate");
    CoMemory mix, closest;
    checked(client->GetMixFormat(&mix.p), "GetMixFormat");
    WAVEFORMATEX preferred{WAVE_FORMAT_PCM, 2, Rate, Rate * 4, 4, 16, 0};
    HRESULT support = client->IsFormatSupported(AUDCLNT_SHAREMODE_SHARED, &preferred, &closest.p);
    const WAVEFORMATEX* format = support == S_OK ? &preferred : closest.p;
    if (!format || !encoding(format)) format = mix.p;
    const char* kind = encoding(format);
    LARGE_INTEGER freq{};
    QueryPerformanceFrequency(&freq);
    {
        std::ofstream f(out / "native-format.tsv");
        f << "endpoint_id\t"; for (const wchar_t* c = id; *c; ++c) f << char(*c);
        f << "\nmode\tshared_capture\nrequested_hresult\t" << int32_t(support)
          << "\nrate\t" << format->nSamplesPerSec << "\nchannels\t" << format->nChannels
          << "\nframe_bytes\t" << format->nBlockAlign << "\nencoding\t" << (kind ? kind : "unsupported")
          << "\nqpc_frequency\t" << freq.QuadPart << "\nclient_wfx_hex\t";
        bytes(f, format);
        f << "\nmix_wfx_hex\t"; bytes(f, mix.p);
        f << "\nclosest_wfx_hex\t"; bytes(f, closest.p);
        f << '\n';
        if (!f) throw Failure{"format_export", E_FAIL};
    }
    if (!kind) throw Failure{"comparable_format", AUDCLNT_E_UNSUPPORTED_FORMAT};
    checked(client->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, 1000000, 0, format, nullptr), "Initialize");
    checked(client->GetService(__uuidof(IAudioCaptureClient), packets.out()), "GetService");
    if (probe) return 0; // Does not Start or take samples.

    const size_t stride = format->nBlockAlign;
    std::vector<uint8_t> pcm(size_t(Rate) * Seconds * stride);
    std::vector<Packet> ledger(PacketLimit);
    std::atomic<size_t> published{}, saved{};
    std::atomic<bool> done{}, exportFailed{}, armed{};
    std::thread exporter([&] {
        std::ofstream data(out / "native.pcm", std::ios::binary), index(out / "native-packets.tsv", std::ios::binary);
        index << "seq\toffset\tframes\tposition\tqpc100\tflags\tread_before_ticks\trelease_after_ticks\n";
        while (data && index) {
            size_t begin = saved.load(), end = published.load();
            if (begin != end) {
                const auto& last = ledger[end - 1];
                auto firstByte = ledger[begin].offset * stride;
                auto nextByte = (last.offset + last.frames) * stride;
                data.write(reinterpret_cast<const char*>(pcm.data() + firstByte), nextByte - firstByte);
                data.flush();
                if (!data) break;
                for (size_t i = begin; i < end; ++i) {
                    const auto& p = ledger[i];
                    index << i << '\t' << p.offset << '\t' << p.frames << '\t' << p.position << '\t'
                          << p.qpc100 << '\t' << p.flags << '\t' << p.readBefore << '\t' << p.releaseAfter << '\n';
                }
                index.flush();
                if (!index) break;
                saved.store(end);
                if (!armed.exchange(true)) {
                    std::ofstream ready(out / "native-ready");
                    if (!ready) break;
                }
            } else if (done.load()) {
                if (end == published.load()) return;
            } else {
                std::this_thread::sleep_for(std::chrono::milliseconds(75));
            }
        }
        exportFailed.store(true);
    });

    int64_t start{}, stop{};
    uint64_t offset = 0, empty = 0;
    size_t peak = 0;
    Failure error{"none", S_OK};
    bool active = false;
    HRESULT stopped = S_FALSE;
    try {
        checked(client->Start(), "Start");
        active = true;
        start = ticks();
        const auto limit = Clock::now() + std::chrono::seconds(Seconds);
        while (!fs::exists(out / "stop-native")) {
            if (Clock::now() >= limit) throw Failure{"deadline", E_ABORT};
            if (exportFailed.load()) throw Failure{"export_io", E_FAIL};
            if (published.load() - saved.load() > 4096) throw Failure{"export_backlog", E_ABORT};
            UINT32 next{};
            checked(packets->GetNextPacketSize(&next), "GetNextPacketSize");
            while (next) {
                BYTE* data{};
                UINT32 frames{};
                DWORD flags{};
                UINT64 position{}, qpc{};
                const auto before = ticks();
                const auto hr = packets->GetBuffer(&data, &frames, &flags, &position, &qpc);
                checked(hr, "GetBuffer");
                if (hr == AUDCLNT_S_BUFFER_EMPTY || !frames) { ++empty; break; }
                const auto count = published.load();
                const bool fits = count < ledger.size() && offset + frames <= pcm.size() / stride;
                const bool silent = (flags & AUDCLNT_BUFFERFLAGS_SILENT) != 0;
                if (fits && silent) std::memset(pcm.data() + offset * stride, 0, frames * stride);
                else if (fits && data) std::memcpy(pcm.data() + offset * stride, data, frames * stride);
                checked(packets->ReleaseBuffer(frames), "ReleaseBuffer");
                const auto after = ticks();
                if (!fits || (!silent && !data)) throw Failure{"packet_capacity_or_data", E_FAIL};
                ledger[count] = {offset, position, qpc, before, after, frames, flags};
                offset += frames;
                published.store(count + 1);
                // The consumer can observe count+1 immediately; read published after saved.
                const auto consumed = saved.load();
                peak = (std::max)(peak, count + 1 - consumed);
                checked(packets->GetNextPacketSize(&next), "GetNextPacketSize");
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(3));
        }
    } catch (const Failure& failure) {
        error = failure;
    } catch (...) {
        error = {"capture_exception", E_FAIL};
    }
    if (active) stopped = client->Stop();
    stop = ticks();
    done.store(true);
    exporter.join();
    std::ofstream result(out / "native-result.tsv");
    result << "stage\t" << error.stage << "\nhresult\t" << int32_t(error.hr)
           << "\nstop_hresult\t" << int32_t(stopped) << "\nstart_ticks\t" << start << "\nstop_ticks\t" << stop
           << "\npackets\t" << published.load() << "\nsaved\t" << saved.load()
           << "\nframes\t" << offset << "\nempty_reads\t" << empty << "\nqueue_peak_packets\t" << peak
           << "\nexport_failed\t" << exportFailed.load() << '\n';
    return !result || FAILED(error.hr) || stopped != S_OK || exportFailed.load() || saved.load() != published.load();
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 4 || (std::wstring(argv[1]) != L"probe" && std::wstring(argv[1]) != L"capture")) return 2;
    try {
        return capture(argv[2], argv[3], std::wstring(argv[1]) == L"probe");
    } catch (const Failure& failure) {
        std::cerr << failure.stage << " HRESULT=" << int32_t(failure.hr) << '\n';
    } catch (const std::exception& failure) {
        std::cerr << failure.what() << '\n';
    }
    return 1;
}
