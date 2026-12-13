import SwiftUI

/// Asked once, before the first photo would leave the iPhone.
///
/// Names the third party (Google Gemini, through Firebase AI Logic), says what is
/// sent and what isn't, and offers an on-device choice of equal weight.
struct CloudPhotoConsentSheet: View {
    let onChoice: (CloudPhotoConsent) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Image(systemName: "photo.badge.arrow.down")
                .font(.system(size: 36))
                .foregroundColor(.cyan)
                .padding(.top, 28)

            Text("Send specimen photos to Google Gemini?")
                .font(.system(size: 22, weight: .bold, design: .rounded))

            VStack(alignment: .leading, spacing: 10) {
                Label("For the best identification, each scan sends the specimen photo to Google's Gemini model through Firebase AI Logic.", systemImage: "sparkles")
                Label("The photo is downscaled first. Your name, location and account details are not sent with it.", systemImage: "lock.shield")
                Label("If you keep photos on this iPhone, the app ranks the measured color instead. A short text description of the color may still be ranked by Gemini on iPhones without Apple Intelligence.", systemImage: "iphone")
                Label("You can change this any time in Settings.", systemImage: "gearshape")
            }
            .font(.system(size: 14))
            .foregroundColor(.secondary)

            Spacer()

            Button {
                onChoice(.allowed)
            } label: {
                Text("Allow photo sharing")
                    .font(.system(size: 16, weight: .bold))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 14)
                    .background(Color.cyan)
                    .foregroundColor(.black)
                    .clipShape(RoundedRectangle(cornerRadius: 14))
            }

            Button {
                onChoice(.declined)
            } label: {
                Text("Keep photos on this iPhone")
                    .font(.system(size: 16, weight: .semibold))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 14)
                    .background(Color.secondary.opacity(0.15))
                    .clipShape(RoundedRectangle(cornerRadius: 14))
            }
            .padding(.bottom, 20)
        }
        .padding(.horizontal, 24)
        .presentationDetents([.large])
    }
}
