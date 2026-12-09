import SwiftUI
import WebKit

@main
struct MacroTerminalApp: App {
    var body: some Scene { WindowGroup { RootView() } }
}

struct RootView: View {
    @AppStorage("serverURL") private var saved = ""
    @State private var field = ""
    @State private var reload = 0
    var body: some View {
        ZStack {
            Color(red: 0.035, green: 0.035, blue: 0.04).ignoresSafeArea()
            if let url = URL(string: saved), !saved.isEmpty {
                WebView(url: url, reload: reload).ignoresSafeArea(edges: .bottom)
                    .onShake { reload += 1 }
            } else {
                VStack(spacing: 14) {
                    Text("Macro Terminal").font(.title.bold()).foregroundColor(.white)
                    Text("Colle l'adresse de ton serveur\n(avec ?k=TON_CODE à la fin)").multilineTextAlignment(.center).foregroundColor(.gray)
                    TextField("https://mon-terminal.onrender.com/?k=...", text: $field)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .padding().background(Color(white: 0.12)).cornerRadius(8).foregroundColor(.white)
                    Button("Ouvrir") { saved = field.trimmingCharacters(in: .whitespaces) }
                        .padding(.horizontal, 30).padding(.vertical, 10)
                        .background(Color.orange).foregroundColor(.black).cornerRadius(8)
                }.padding()
            }
        }.preferredColorScheme(.dark)
    }
}

struct WebView: UIViewRepresentable {
    let url: URL
    let reload: Int
    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()          // garde le code d'accès et les connexions
        cfg.allowsInlineMediaPlayback = true
        let w = WKWebView(frame: .zero, configuration: cfg)
        w.isOpaque = false
        w.backgroundColor = UIColor(red: 0.035, green: 0.035, blue: 0.04, alpha: 1)
        w.allowsBackForwardNavigationGestures = true
        w.load(URLRequest(url: url))
        return w
    }
    func updateUIView(_ w: WKWebView, context: Context) {
        if context.coordinator.last != reload { context.coordinator.last = reload; w.reload() }
    }
    func makeCoordinator() -> Coord { Coord() }
    class Coord { var last = 0 }
}

extension View {
    func onShake(_ f: @escaping () -> Void) -> some View {
        onReceive(NotificationCenter.default.publisher(for: UIDevice.deviceDidShakeNotification)) { _ in f() }
    }
}
extension UIDevice { static let deviceDidShakeNotification = Notification.Name("shake") }
extension UIWindow {
    open override func motionEnded(_ m: UIEvent.EventSubtype, with e: UIEvent?) {
        if m == .motionShake { NotificationCenter.default.post(name: UIDevice.deviceDidShakeNotification, object: nil) }
    }
}
