import Foundation
#if canImport(Network)
import Network
#endif
#if canImport(CryptoKit)
import CryptoKit
#endif
#if canImport(Security)
import Security
#endif

public struct DiscoveredBonjourHost: Identifiable, Equatable, Sendable {
    public let id: String
    public let name: String
    public let serviceType: String

    public init(id: String, name: String, serviceType: String = WireConstants.bonjourServiceType) {
        self.id = id
        self.name = name
        self.serviceType = serviceType
    }
}

#if canImport(Network) && canImport(Security) && canImport(CryptoKit)
public final class NetworkTLSClient: MobileTransport {
    public let peerPin: TLSIdentityPin
    private let connection: NWConnection
    private let queue = DispatchQueue(label: "io.github.cherwinyu.buttonpoint.ios.tls")

    public init(host: String, port: UInt16, expectedPin: TLSIdentityPin) throws {
        guard let nwPort = NWEndpoint.Port(rawValue: port) else {
            throw PairingError.invalidHostEndpoint("\(host):\(port)")
        }
        self.peerPin = expectedPin

        let tlsOptions = NWProtocolTLS.Options()
        sec_protocol_options_set_min_tls_protocol_version(tlsOptions.securityProtocolOptions, .TLSv13)
        sec_protocol_options_set_verify_block(
            tlsOptions.securityProtocolOptions,
            { _, trust, completion in
                let secTrust = sec_trust_copy_ref(trust).takeRetainedValue()
                guard let chain = SecTrustCopyCertificateChain(secTrust) as? [SecCertificate],
                      let leaf = chain.first else {
                    completion(false)
                    return
                }
                let der = SecCertificateCopyData(leaf) as Data
                let digest = SHA256.hash(data: der).map { String(format: "%02x", $0) }.joined()
                let observed = "tls-sha256:\(digest)"
                completion(observed == expectedPin.rawValue)
            },
            queue
        )

        let params = NWParameters(tls: tlsOptions, tcp: NWProtocolTCP.Options())
        self.connection = NWConnection(host: NWEndpoint.Host(host), port: nwPort, using: params)
    }

    public func start(onStateChange: @escaping @Sendable (Bool) -> Void) {
        connection.stateUpdateHandler = { state in
            switch state {
            case .ready:
                onStateChange(true)
            case .failed, .cancelled:
                onStateChange(false)
            default:
                break
            }
        }
        connection.start(queue: queue)
    }

    public func send(_ frame: Data) throws {
        connection.send(content: frame, completion: .contentProcessed { _ in })
    }

    public func close() {
        connection.cancel()
    }
}
#endif
