import Foundation

/// Current user info as returned by `GET /v1/me`.
public struct CurrentUser: Decodable, Sendable {
    public let userId: String?
    public let email: String?
    public let role: String
    /// Signed in to try a demo server as its viewer (`POST /v1/auth/demo`):
    /// a session that may only read. Servers before the demo leave it out.
    public let demo: Bool
    /// Looks after the server itself, not only an account on it.
    public let serverAdmin: Bool

    /// Display name: email if available, otherwise role.
    public var displayName: String {
        email ?? role
    }

    public init(userId: String?, email: String?, role: String, demo: Bool = false, serverAdmin: Bool = false) {
        self.userId = userId
        self.email = email
        self.role = role
        self.demo = demo
        self.serverAdmin = serverAdmin
    }

    private enum CodingKeys: String, CodingKey {
        case userId, email, role, demo, serverAdmin
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        userId = try c.decodeIfPresent(String.self, forKey: .userId)
        email = try c.decodeIfPresent(String.self, forKey: .email)
        role = try c.decode(String.self, forKey: .role)
        demo = try c.decodeIfPresent(Bool.self, forKey: .demo) ?? false
        serverAdmin = try c.decodeIfPresent(Bool.self, forKey: .serverAdmin) ?? false
    }
}
