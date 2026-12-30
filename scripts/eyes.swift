// eyes PLIK t1 t2 ... -> "t x0,y0,x1,y1,ex,ey,hx ..." (ułamki kadru, góra = 0): ramka twarzy, punkt między oczami i środek głowy
// hx: środek szerokości głowy na wysokości oczu i czoła, z maski osoby (Vision); bez maski środek ramki twarzy
import AVFoundation
import Vision
let args = CommandLine.arguments

func headX(_ m: CVPixelBuffer?, _ q: CGRect, _ eyeY: CGFloat) -> CGFloat {
    guard let m = m else { return q.midX }
    CVPixelBufferLockBaseAddress(m, .readOnly); defer { CVPixelBufferUnlockBaseAddress(m, .readOnly) }
    let w = CVPixelBufferGetWidth(m), h = CVPixelBufferGetHeight(m), row = CVPixelBufferGetBytesPerRow(m)
    let p = CVPixelBufferGetBaseAddress(m)!.assumingMemoryBound(to: UInt8.self); var l: [Int] = [], r: [Int] = []
    for k in 0..<8 {
        let y = min(h - 1, max(0, Int((1 - (eyeY + q.height * 0.06 * CGFloat(k))) * CGFloat(h))))
        var a = min(w - 1, max(0, Int(q.midX * CGFloat(w)))), b = a
        if p[y * row + a] < 128 { continue }
        while a > 0 && p[y * row + a - 1] >= 128 { a -= 1 }
        while b < w - 1 && p[y * row + b + 1] >= 128 { b += 1 }
        l.append(a); r.append(b)
    }
    if l.count < 4 { return q.midX }
    let x0 = CGFloat(l.sorted()[l.count / 2]) / CGFloat(w), x1 = CGFloat(r.sorted()[r.count / 2]) / CGFloat(w)
    return x1 - x0 < 1.6 * q.width ? (x0 + x1) / 2 : q.midX   // szerzej: w pasie jest coś poza głową
}
let gen = AVAssetImageGenerator(asset: AVURLAsset(url: URL(fileURLWithPath: args[1])))
gen.appliesPreferredTrackTransform = true
gen.requestedTimeToleranceBefore = CMTime(value: 1, timescale: 60)   // dokładna klatka: przy krótkim ujęciu 0,1 s obok to już inne ujęcie
gen.requestedTimeToleranceAfter = CMTime(value: 1, timescale: 60)
gen.maximumSize = CGSize(width: 1280, height: 1280)   // jak pomiar v7: inna wielkość przesuwa punkt o 1-2 px i zmienia próg 2%
for s in args.dropFirst(2) {
    var line = s
    if let img = try? gen.copyCGImage(at: CMTime(seconds: Double(s)!, preferredTimescale: 60000), actualTime: nil) {
        let req = VNDetectFaceLandmarksRequest()
        let seg = VNGeneratePersonSegmentationRequest(); seg.qualityLevel = .balanced; seg.outputPixelFormat = kCVPixelFormatType_OneComponent8
        try? VNImageRequestHandler(cgImage: img, options: [:]).perform([req, seg])
        let W = CGFloat(img.width), H = CGFloat(img.height)
        for f in req.results ?? [] {
            guard let l = f.landmarks?.leftEye, let r = f.landmarks?.rightEye else { continue }
            func mid(_ x: VNFaceLandmarkRegion2D) -> CGPoint {
                let p = x.pointsInImage(imageSize: CGSize(width: W, height: H))
                return CGPoint(x: p.map { $0.x }.reduce(0, +) / CGFloat(p.count), y: p.map { $0.y }.reduce(0, +) / CGFloat(p.count))
            }
            let a = mid(l), b = mid(r), q = f.boundingBox
            line += String(format: " %.4f,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f", q.minX, 1 - q.maxY, q.maxX, 1 - q.minY, (a.x + b.x) / 2 / W, 1 - (a.y + b.y) / 2 / H, headX(seg.results?.first?.pixelBuffer, q, (a.y + b.y) / 2 / H))
        }
    }
    print(line)
}
