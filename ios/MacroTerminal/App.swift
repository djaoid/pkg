import SwiftUI
import WebKit

@main
struct MacroTerminalApp: App {
    var body: some Scene { WindowGroup { RootView() } }
}

struct RootView: View {
    @AppStorage("serverURL") private var saved = ""
    @State private var field = ""
    var body: some View {
        ZStack {
            Color(red: 0.035, green: 0.035, blue: 0.04).ignoresSafeArea()
            if let url = URL(string: saved), !saved.isEmpty {
                WebView(url: url).ignoresSafeArea(edges: .bottom)
            } else {
                VStack(spacing: 14) {
                    Text("Macro Terminal").font(.title.bold()).foregroundColor(.white)
                    Text("Colle l'adresse de ton serveur").foregroundColor(.gray)
                    TextField("https://...", text: $field)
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
    func makeUIView(context: Context) -> WKWebView {
        let w = WKWebView()
        w.isOpaque = false
        w.backgroundColor = UIColor(red: 0.035, green: 0.035, blue: 0.04, alpha: 1)
        w.load(URLRequest(url: url))
        return w
    }
    func updateUIView(_ w: WKWebView, context: Context) {}
}
