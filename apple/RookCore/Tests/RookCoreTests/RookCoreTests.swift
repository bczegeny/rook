import XCTest
@testable import RookCore

final class RookCoreTests: XCTestCase {

    // MARK: - SSEParser Tests

    func testSSEParserParsesSingleCompleteEvent() {
        var parser = SSEParser()
        let raw = "id: 42\nevent: request\ndata: {\"turn\":\"t-1\",\"state\":\"answered\"}\n\n"
        let events = parser.feed(raw)

        XCTAssertEqual(events.count, 1)
        XCTAssertEqual(events[0].id, 42)
        XCTAssertEqual(events[0].event, "request")
        XCTAssertEqual(events[0].data, "{\"turn\":\"t-1\",\"state\":\"answered\"}")
    }

    func testSSEParserHandlesChunkedIncrementalFramesAndCRLF() {
        var parser = SSEParser()
        XCTAssertTrue(parser.feed("retry: 1000\r\n: hello\r\n\r\n").isEmpty)
        XCTAssertTrue(parser.feed("event: spe").isEmpty)
        XCTAssertTrue(parser.feed("ech\r\ndata: {\"id\":\"clip-1\"").isEmpty)
        let events = parser.feed(",\"turn\":\"t-9\"}\r\n\r\n: keepalive\r\n\r\n")

        XCTAssertEqual(events.count, 1)
        XCTAssertNil(events[0].id)
        XCTAssertEqual(events[0].event, "speech")
        let payload = events[0].decodePayload(RookSpeechEventPayload.self)
        XCTAssertEqual(payload?.id, "clip-1")
        XCTAssertEqual(payload?.turn, "t-9")
    }

    func testSSEParserJoinsMultilineDataAndHandlesUTF8SplitAcrossDataChunks() {
        var parser = SSEParser()
        let full = "id: 7\nevent: draft\ndata: hello\ndata: world 🌍\n\n"
        let bytes = Array(full.utf8)
        // Split right in the middle of the 4-byte emoji UTF-8 sequence.
        let splitIndex = bytes.count - 4
        let first = Data(bytes[0..<splitIndex])
        let second = Data(bytes[splitIndex..<bytes.count])

        XCTAssertTrue(parser.feed(first).isEmpty)
        let events = parser.feed(second)
        XCTAssertEqual(events.count, 1)
        XCTAssertEqual(events[0].id, 7)
        XCTAssertEqual(events[0].event, "draft")
        XCTAssertEqual(events[0].data, "hello\nworld 🌍")
    }

    // MARK: - RookEndpointConfig Tests

    func testEndpointConfigPrefersLANBeforeRemoteAndNormalizesURLs() {
        let config = RookEndpointConfig(
            lanBaseURLString: " 192.168.1.42:47326/ ",
            remoteBaseURLString: "https://my-mac.example.ts.net/"
        )

        let candidates = config.candidateBaseURLs()
        XCTAssertEqual(candidates.map(\.absoluteString), [
            "http://192.168.1.42:47326",
            "https://my-mac.example.ts.net",
        ])

        XCTAssertEqual(
            config.originHeader(for: candidates[0]),
            "http://192.168.1.42:47326"
        )
        XCTAssertEqual(
            config.originHeader(for: candidates[1]),
            "https://my-mac.example.ts.net"
        )
    }

    func testEndpointConfigBuildsRookEndpointURLs() throws {
        let config = RookEndpointConfig(
            lanBaseURLString: "http://192.168.1.10:47326",
            remoteBaseURLString: ""
        )
        let base = try XCTUnwrap(config.candidateBaseURLs().first)

        XCTAssertEqual(
            config.speechURL(base: base, speechID: "clip-9")?.absoluteString,
            "http://192.168.1.10:47326/speech/clip-9?format=m4a"
        )
        XCTAssertEqual(
            config.turnSpeechURL(base: base, turnID: "turn-42")?.absoluteString,
            "http://192.168.1.10:47326/speech/turn/turn-42?format=m4a"
        )
        XCTAssertEqual(
            config.eventsURL(base: base, after: 123)?.absoluteString,
            "http://192.168.1.10:47326/events?after=123"
        )
    }

    func testEndpointConfigOmitsDefaultPortsInOriginHeader() throws {
        let config = RookEndpointConfig(
            lanBaseURLString: "http://192.168.1.10:80",
            remoteBaseURLString: "https://rook.example.com:443"
        )
        let candidates = config.candidateBaseURLs()
        XCTAssertEqual(candidates.count, 2)
        XCTAssertEqual(config.originHeader(for: candidates[0]), "http://192.168.1.10")
        XCTAssertEqual(config.originHeader(for: candidates[1]), "https://rook.example.com")
    }

    // MARK: - RookSnapshot Decoding Tests

    func testSnapshotDecodingFromServerPayload() throws {
        let json = """
        {
          "protocol": 4,
          "cursor": 108,
          "state": "ready",
          "dark": false,
          "requests": [
            {
              "turn": "t-100",
              "source": "spoken",
              "client": "dev-1",
              "text": "What is on my schedule?",
              "state": "answered",
              "answer": "You have a design sync at 2 PM.",
              "at": 1733900000.5
            },
            {
              "turn": "t-101",
              "source": "typed",
              "client": "dev-1",
              "text": "Check the build status",
              "state": "queued",
              "answer": null,
              "at": 1733900010.0
            }
          ],
          "notices": [
            {
              "id": 3,
              "kind": "watch",
              "at": 1733900005.0
            }
          ],
          "focus": {
            "topic": "Deep work",
            "until": 1733903600.0
          }
        }
        """

        let snapshot = try JSONDecoder().decode(RookSnapshot.self, from: Data(json.utf8))
        XCTAssertEqual(snapshot.protocolVersion, 4)
        XCTAssertEqual(snapshot.cursor, 108)
        XCTAssertEqual(snapshot.state, "ready")
        XCTAssertFalse(snapshot.dark)
        XCTAssertEqual(snapshot.requests.count, 2)
        XCTAssertEqual(snapshot.requests[0].turn, "t-100")
        XCTAssertTrue(snapshot.requests[0].isAnswered)
        XCTAssertFalse(snapshot.requests[1].isAnswered)
        XCTAssertTrue(snapshot.requests[1].isInFlight)
        XCTAssertEqual(snapshot.latestAnsweredExchange?.turn, "t-100")
        XCTAssertEqual(snapshot.notices.count, 1)
        XCTAssertEqual(snapshot.focus?.topic, "Deep work")
    }

    func testSnapshotDecodingDefaultsProtocolToOneWhenMissing() throws {
        let json = """
        {
          "cursor": 0,
          "requests": []
        }
        """
        let snapshot = try JSONDecoder().decode(RookSnapshot.self, from: Data(json.utf8))
        XCTAssertEqual(snapshot.protocolVersion, 1)
        XCTAssertEqual(snapshot.state, "ready")
        XCTAssertFalse(snapshot.dark)
        XCTAssertTrue(snapshot.notices.isEmpty)
    }

    // MARK: - BusyStatus Gating Tests

    func testBusyStatusGatingLogic() {
        let idleNoHeadphones = BusyStatus(
            inCall: false,
            bluetoothHFPActive: false,
            otherAudioActive: false,
            headphonesConnected: false
        )
        XCTAssertFalse(idleNoHeadphones.isBusy)
        XCTAssertFalse(idleNoHeadphones.shouldHoldWalkAwayPlayback)
        XCTAssertFalse(idleNoHeadphones.canAutoPlayWalkAway)
        XCTAssertNil(idleNoHeadphones.reasonSummary)

        let idleWithAirPods = BusyStatus(
            inCall: false,
            bluetoothHFPActive: false,
            otherAudioActive: false,
            headphonesConnected: true
        )
        XCTAssertFalse(idleWithAirPods.isBusy)
        XCTAssertTrue(idleWithAirPods.canAutoPlayWalkAway)

        let onPhoneCall = BusyStatus(
            inCall: true,
            bluetoothHFPActive: false,
            otherAudioActive: false,
            headphonesConnected: true
        )
        XCTAssertTrue(onPhoneCall.isBusy)
        XCTAssertTrue(onPhoneCall.shouldHoldWalkAwayPlayback)
        XCTAssertFalse(onPhoneCall.canAutoPlayWalkAway)
        XCTAssertNotNil(onPhoneCall.reasonSummary)

        let onHFPMeeting = BusyStatus(
            inCall: false,
            bluetoothHFPActive: true,
            otherAudioActive: false,
            headphonesConnected: true
        )
        XCTAssertTrue(onHFPMeeting.isBusy)
        XCTAssertTrue(onHFPMeeting.shouldHoldWalkAwayPlayback)

        let listeningToPodcast = BusyStatus(
            inCall: false,
            bluetoothHFPActive: false,
            otherAudioActive: true,
            headphonesConnected: true
        )
        XCTAssertTrue(listeningToPodcast.isBusy)
        XCTAssertTrue(listeningToPodcast.shouldHoldWalkAwayPlayback)
    }

    // MARK: - Cookie Extraction & Failover Client Tests

    func testExtractDeviceCookieFromSetCookieHeader() {
        let header = "rook_device=abcDEF1234567890_token; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict; Secure"
        XCTAssertEqual(RookClient.extractDeviceCookie(from: header), "abcDEF1234567890_token")
        XCTAssertNil(RookClient.extractDeviceCookie(from: "other=value; Path=/"))
    }

    func testClientFailsOverFromLANToRemoteOnTransportError() async throws {
        let config = RookEndpointConfig(
            lanBaseURLString: "http://192.168.1.10:47326",
            remoteBaseURLString: "https://rook.example.test"
        )

        MockURLProtocol.reset()
        MockURLProtocol.handler = { request in
            guard let url = request.url else {
                throw URLError(.badURL)
            }
            if url.host == "192.168.1.10" {
                throw URLError(.cannotConnectToHost)
            }
            XCTAssertEqual(request.value(forHTTPHeaderField: "Cookie"), "rook_device=test_token_12345678")
            let body = Data("{\"protocol\":4,\"cursor\":5,\"state\":\"ready\",\"requests\":[]}".utf8)
            let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: nil)!
            return (response, body)
        }

        let sessionConfig = URLSessionConfiguration.ephemeral
        sessionConfig.protocolClasses = [MockURLProtocol.self]
        let session = URLSession(configuration: sessionConfig)

        let client = RookClient(config: config, deviceToken: "test_token_12345678", session: session)
        let snapshot = try await client.fetchSnapshot()
        let route = await client.activeRoute

        XCTAssertEqual(snapshot.cursor, 5)
        XCTAssertEqual(route, .remote)
    }

    func testClientReturnsFriendlyUnreachableErrorWhenAllEndpointsFail() async {
        let config = RookEndpointConfig(
            lanBaseURLString: "http://192.168.1.10:47326",
            remoteBaseURLString: "https://rook.example.test"
        )

        MockURLProtocol.reset()
        MockURLProtocol.handler = { _ in
            throw URLError(.timedOut)
        }

        let sessionConfig = URLSessionConfiguration.ephemeral
        sessionConfig.protocolClasses = [MockURLProtocol.self]
        let session = URLSession(configuration: sessionConfig)

        let client = RookClient(config: config, deviceToken: "test_token_12345678", session: session)
        do {
            _ = try await client.fetchSnapshot()
            XCTFail("Expected unreachable error")
        } catch let error as RookClientError {
            if case .unreachable(let message) = error {
                XCTAssertTrue(message.localizedCaseInsensitiveContains("VPN"))
            } else {
                XCTFail("Unexpected RookClientError: \(error)")
            }
        } catch {
            XCTFail("Unexpected error: \(error)")
        }
    }

    func testClientPairSendsOriginAndStoresDeviceCookie() async throws {
        let config = RookEndpointConfig(lanBaseURLString: "http://192.168.1.10:47326")
        MockURLProtocol.reset()
        MockURLProtocol.handler = { request in
            XCTAssertEqual(request.httpMethod, "POST")
            XCTAssertEqual(request.url?.path, "/pair")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Origin"), "http://192.168.1.10:47326")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: 200,
                httpVersion: "HTTP/1.1",
                headerFields: [
                    "Set-Cookie": "rook_device=paired_secret_token_999; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict",
                ]
            )!
            let body = Data("{\"ok\":true,\"device\":{\"id\":\"dev-9\",\"name\":\"Pocket Phone\"}}".utf8)
            return (response, body)
        }

        let sessionConfig = URLSessionConfiguration.ephemeral
        sessionConfig.protocolClasses = [MockURLProtocol.self]
        let client = RookClient(config: config, session: URLSession(configuration: sessionConfig))

        let paired = try await client.pair(code: "AB23CD", deviceName: "Pocket Phone")
        let storedToken = await client.deviceToken
        XCTAssertEqual(paired.device.id, "dev-9")
        XCTAssertEqual(paired.device.name, "Pocket Phone")
        XCTAssertEqual(paired.token, "paired_secret_token_999")
        XCTAssertEqual(storedToken, "paired_secret_token_999")
    }

    func testClientUploadAudioAndFetchSpeechContracts() async throws {
        let config = RookEndpointConfig(lanBaseURLString: "http://192.168.1.10:47326")
        MockURLProtocol.reset()
        MockURLProtocol.handler = { request in
            guard let url = request.url else { throw URLError(.badURL) }
            if url.path == "/audio" {
                XCTAssertEqual(request.httpMethod, "POST")
                XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "audio/mp4")
                XCTAssertEqual(request.value(forHTTPHeaderField: "X-Rook-Command"), "cmd-voice-1")
                XCTAssertEqual(request.value(forHTTPHeaderField: "Origin"), "http://192.168.1.10:47326")
                XCTAssertEqual(request.value(forHTTPHeaderField: "Cookie"), "rook_device=tok_1234567890abcdef")
                let resp = HTTPURLResponse(url: url, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: nil)!
                return (resp, Data("{\"ok\":true,\"turn\":\"turn-voice-1\",\"status\":\"admitted\"}".utf8))
            }
            if url.path == "/speech/clip-42" {
                XCTAssertEqual(url.query, "format=m4a")
                let resp = HTTPURLResponse(url: url, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: nil)!
                return (resp, Data([0x00, 0x00, 0x00, 0x18]))
            }
            if url.path == "/speech/turn/turn-voice-1" {
                XCTAssertEqual(url.query, "format=m4a")
                let resp = HTTPURLResponse(url: url, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: nil)!
                return (resp, Data([0x01, 0x02, 0x03]))
            }
            XCTFail("Unexpected path: \(url.absoluteString)")
            throw URLError(.badURL)
        }

        let sessionConfig = URLSessionConfiguration.ephemeral
        sessionConfig.protocolClasses = [MockURLProtocol.self]
        let client = RookClient(
            config: config,
            deviceToken: "tok_1234567890abcdef",
            session: URLSession(configuration: sessionConfig)
        )

        let upload = try await client.uploadAudio(m4aData: Data([0xAA, 0xBB]), commandID: "cmd-voice-1")
        XCTAssertTrue(upload.ok)
        XCTAssertEqual(upload.turn, "turn-voice-1")

        let clipData = try await client.fetchSpeech(id: "clip-42")
        XCTAssertEqual(clipData, Data([0x00, 0x00, 0x00, 0x18]))

        let turnData = try await client.fetchTurnSpeech(turnID: "turn-voice-1")
        XCTAssertEqual(turnData, Data([0x01, 0x02, 0x03]))
    }

    // MARK: - Editorial Transcript Filtering, Notice Payload & Silent WAV Tests

    func testExchangeFiltersSilentPassAndLabelsInternalPrompts() {
        let spoken = RookExchange(
            turn: "t-1",
            source: "spoken",
            text: "How are builds looking?",
            state: "answered",
            answer: "Everything is green.\n\nDetails below."
        )
        XCTAssertTrue(spoken.isHumanPrompt)
        XCTAssertFalse(spoken.isSilentPass)
        XCTAssertEqual(spoken.sourceMetadataLabel, "SPOKEN")
        XCTAssertEqual(spoken.spokenPreview, "Everything is green.")

        let watchPass = RookExchange(
            turn: "t-2",
            source: "watch",
            text: "Watcher polled 3 panes.",
            state: "answered",
            answer: " PASS \n"
        )
        XCTAssertFalse(watchPass.isHumanPrompt)
        XCTAssertTrue(watchPass.isSilentPass)
        XCTAssertEqual(watchPass.internalPromptLabel, "Watcher context")
        XCTAssertEqual(watchPass.sourceMetadataLabel, "WATCHER")

        let startup = RookExchange(
            turn: "t-3",
            source: "startup",
            text: "Booted with 2 notices.",
            state: "answered",
            answer: "Good afternoon, all systems are ready."
        )
        XCTAssertFalse(startup.isHumanPrompt)
        XCTAssertFalse(startup.isSilentPass)
        XCTAssertEqual(startup.internalPromptLabel, "Startup prompt")

        let batch = RookExchange(turn: "t-4", source: "batch", text: "Queued items", state: "answered", answer: "Two tasks finished.")
        XCTAssertEqual(batch.internalPromptLabel, "Queued updates prompt")

        let timer = RookExchange(turn: "t-5", source: "timer", text: "Timer due", state: "answered", answer: "Time to stretch.")
        XCTAssertEqual(timer.internalPromptLabel, "Timer prompt")

        // Human turns that happen to say "PASS" are never silently hidden.
        let humanPass = RookExchange(turn: "t-6", source: "typed", text: "Say PASS", state: "answered", answer: "PASS")
        XCTAssertTrue(humanPass.isHumanPrompt)
        XCTAssertFalse(humanPass.isSilentPass)
    }

    func testNoticeEventPayloadDecodesBodyAndTurn() {
        let event = RookEvent(
            id: 55,
            event: "notice",
            data: "{\"kind\":\"watch\",\"turn\":\"t-99\",\"text\":\"Build finished cleanly.\"}"
        )
        let payload = event.decodePayload(RookNoticeEventPayload.self)
        XCTAssertEqual(payload?.kind, "watch")
        XCTAssertEqual(payload?.turn, "t-99")
        XCTAssertEqual(payload?.displayBody, "Build finished cleanly.")
    }

    func testSilentWAVGeneratorBuildsValidZeroAmplitudePCMHeader() {
        let wav = SilentWAVGenerator.makeData(sampleRate: 8_000, durationSeconds: 1)
        // 44-byte RIFF header + 8000 samples * 2 bytes (16-bit mono) = 16044 bytes.
        XCTAssertEqual(wav.count, 16_044)
        XCTAssertEqual(String(data: wav[0..<4], encoding: .ascii), "RIFF")
        XCTAssertEqual(String(data: wav[8..<12], encoding: .ascii), "WAVE")
        XCTAssertEqual(String(data: wav[12..<16], encoding: .ascii), "fmt ")
        XCTAssertEqual(String(data: wav[36..<40], encoding: .ascii), "data")
        // Verify PCM audio payload is strictly zero-amplitude silence.
        XCTAssertTrue(wav[44...].allSatisfy { $0 == 0 })
    }

    func testExchangeSpokenAndWrittenDetailsSplit() {
        let multi = RookExchange(
            turn: "t-1",
            source: "spoken",
            text: "Status?",
            state: "answered",
            answer: "All tests are green and the build is ready.\n\n**Summary of changes:**\n- Updated `ContentView.swift`"
        )
        XCTAssertEqual(multi.spokenParagraph, "All tests are green and the build is ready.")
        XCTAssertEqual(multi.writtenDetails, "**Summary of changes:**\n- Updated `ContentView.swift`")

        let single = RookExchange(
            turn: "t-2",
            source: "spoken",
            text: "Hi",
            state: "answered",
            answer: "Just a short spoken reply."
        )
        XCTAssertEqual(single.spokenParagraph, "Just a short spoken reply.")
        XCTAssertNil(single.writtenDetails)
    }

    func testExchangeAutoDeliverRouting() {
        let deskTurn = RookExchange(turn: "t-d", source: "spoken", client: "desktop", text: "Hi", state: "answered", answer: "Hello")
        XCTAssertTrue(deskTurn.isDesktopHumanTurn)
        XCTAssertFalse(deskTurn.shouldAutoDeliverOnPhone(route: "desktop"))
        XCTAssertFalse(deskTurn.shouldAutoDeliverOnPhone(route: nil))

        let phoneTurn = RookExchange(turn: "t-p", source: "spoken", client: "dev-iphone", text: "Hi", state: "answered", answer: "Hello")
        XCTAssertFalse(phoneTurn.isDesktopHumanTurn)
        XCTAssertTrue(phoneTurn.shouldAutoDeliverOnPhone(route: "phone"))
        XCTAssertTrue(phoneTurn.shouldAutoDeliverOnPhone(route: nil))

        let proactive = RookExchange(turn: "t-w", source: "watch", client: "desktop", text: "ctx", state: "answered", answer: "Update!")
        XCTAssertTrue(proactive.shouldAutoDeliverOnPhone(route: "phone"))
        XCTAssertFalse(proactive.shouldAutoDeliverOnPhone(route: "desktop"))
        XCTAssertFalse(proactive.shouldAutoDeliverOnPhone(route: nil))

        // Unknown/empty client on SSE replay with nil route must fail closed (never echo on phone!).
        let unknownReplay = RookExchange(turn: "t-u", source: "typed", client: "", text: "", state: "answered", answer: "Desk reply")
        XCTAssertFalse(unknownReplay.shouldAutoDeliverOnPhone(route: nil))
        XCTAssertTrue(unknownReplay.shouldAutoDeliverOnPhone(route: "phone"))
    }

    func testSnapshotDecodesCardAndActivityLines() throws {
        let json = """
        {
          "protocol": 4,
          "cursor": 42,
          "state": "permission",
          "dark": false,
          "requests": [],
          "notices": [],
          "card": {
            "id": "card-9",
            "turn": "t-9",
            "tool": "Bash",
            "question": "Allow running git push?",
            "options": [],
            "desk": false,
            "count": 2
          },
          "activity": [
            {"turn": "t-9", "kind": "waiting", "label": "Waiting for approval.", "icon": "waiting"}
          ]
        }
        """
        let snapshot = try JSONDecoder().decode(RookSnapshot.self, from: Data(json.utf8))
        XCTAssertEqual(snapshot.card?.id, "card-9")
        XCTAssertEqual(snapshot.card?.tool, "Bash")
        XCTAssertEqual(snapshot.card?.count, 2)
        XCTAssertEqual(snapshot.card?.desk, false)
        XCTAssertEqual(snapshot.activity.count, 1)
        XCTAssertEqual(snapshot.activity.first?.label, "Waiting for approval.")
    }

    func testLiveActivityStateDerivationPrioritizesCardOverThinking() {
        let card = RookCard(id: "c1", turn: "t1", tool: "Bash", question: "Run deploy script?", desk: false, count: 1)
        let cardState = RookLiveActivityState.from(rookState: "thinking", activityLabel: "Reading file", card: card)
        XCTAssertEqual(cardState.phase, .waitingCard)
        XCTAssertEqual(cardState.statusTitle, "Approval Needed")
        XCTAssertEqual(cardState.detailText, "Run deploy script?")
        XCTAssertEqual(cardState.toolName, "Bash")
        XCTAssertTrue(cardState.isActive)

        let thinking = RookLiveActivityState.from(rookState: "thinking", activityLabel: "Reading a file.")
        XCTAssertEqual(thinking.phase, .thinking)
        XCTAssertEqual(thinking.detailText, "Reading a file.")

        let ready = RookLiveActivityState.from(rookState: "ready")
        XCTAssertEqual(ready.phase, .ready)
        XCTAssertFalse(ready.isActive)
    }

    func testBonjourServiceNormalizesHostAndDefaultPorts() {
        let tls = RookBonjourService(name: "Rook (Studio)", host: "studio.local.", port: 47327, scheme: "https")
        XCTAssertEqual(tls.host, "studio.local")
        XCTAssertEqual(tls.baseURLString, "https://studio.local:47327")

        let defaultHTTPS = RookBonjourService(name: "Rook", host: "rook.local.", port: 443, scheme: "https")
        XCTAssertEqual(defaultHTTPS.baseURLString, "https://rook.local")
    }

    func testShareToRookUploadsImagesAndRetriesOnceOn409ImageMismatch() async throws {
        var imageUploads = 0
        var askAttempts = 0
        var seenCommandIDs: Set<String> = []
        var seenLabels: [String?] = []

        MockURLProtocol.handler = { request in
            let url = request.url!
            if url.path == "/image" {
                imageUploads += 1
                seenCommandIDs.insert(request.value(forHTTPHeaderField: "X-Rook-Command") ?? "")
                seenLabels.append(request.value(forHTTPHeaderField: "X-Rook-Image-Label"))
                let resp = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (resp, Data("{\"ok\":true,\"image\":\"img-\(imageUploads)\"}".utf8))
            }
            if url.path == "/command" {
                askAttempts += 1
                if askAttempts == 1 {
                    let resp = HTTPURLResponse(url: url, statusCode: 409, httpVersion: nil, headerFields: nil)!
                    return (resp, Data("{\"error\":\"images\"}".utf8))
                }
                let resp = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!
                return (resp, Data("{\"ok\":true,\"turn\":\"t-share\"}".utf8))
            }
            XCTFail("Unexpected path \(url.path)")
            throw URLError(.badURL)
        }

        let client = makeMockClient()
        let attachment = RookImageAttachment(data: Data([0xFF, 0xD8, 0xFF, 0xE0]), contentType: "image/jpeg", label: "a photo")
        let response = try await client.shareToRook(images: [attachment], caption: "", commandID: "cmd-share-1")

        XCTAssertTrue(response.ok)
        XCTAssertEqual(response.turn, "t-share")
        XCTAssertEqual(imageUploads, 2)
        XCTAssertEqual(askAttempts, 2)
        XCTAssertEqual(seenCommandIDs, ["cmd-share-1"])
        XCTAssertEqual(seenLabels, ["a photo", "a photo"])
    }

    func testAnswerCardPostsKindCardCommand() async throws {
        var capturedPayload: [String: Any]?
        MockURLProtocol.handler = { request in
            let url = request.url!
            let rawBody: Data? = {
                if let body = request.httpBody { return body }
                guard let stream = request.httpBodyStream else { return nil }
                stream.open()
                defer { stream.close() }
                var data = Data()
                var buffer = [UInt8](repeating: 0, count: 1024)
                while stream.hasBytesAvailable {
                    let count = stream.read(&buffer, maxLength: buffer.count)
                    if count > 0 { data.append(buffer, count: count) } else { break }
                }
                return data
            }()
            if let rawBody {
                capturedPayload = (try? JSONSerialization.jsonObject(with: rawBody)) as? [String: Any]
            }
            let resp = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!
            return (resp, Data("{\"ok\":true}".utf8))
        }

        let client = makeMockClient()
        let res = try await client.answerCard(cardID: "card-7", allow: true, commandID: "cmd-card-7")
        XCTAssertTrue(res.ok)
        XCTAssertEqual(capturedPayload?["kind"] as? String, "card")
        XCTAssertEqual(capturedPayload?["card"] as? String, "card-7")
        XCTAssertEqual(capturedPayload?["allow"] as? Bool, true)
    }

    private func makeMockClient() -> RookClient {
        let config = RookEndpointConfig(lanBaseURLString: "http://192.168.1.10:47326")
        let sessionConfig = URLSessionConfiguration.ephemeral
        sessionConfig.protocolClasses = [MockURLProtocol.self]
        let session = URLSession(configuration: sessionConfig)
        return RookClient(config: config, deviceToken: "test_token_12345678", session: session)
    }
}

private final class MockURLProtocol: URLProtocol, @unchecked Sendable {
    private static let lock = NSLock()
    private static var _handler: ((URLRequest) throws -> (HTTPURLResponse, Data))?

    static var handler: ((URLRequest) throws -> (HTTPURLResponse, Data))? {
        get {
            lock.lock()
            defer { lock.unlock() }
            return _handler
        }
        set {
            lock.lock()
            defer { lock.unlock() }
            _handler = newValue
        }
    }

    static func reset() {
        handler = nil
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let handler = Self.handler else {
            client?.urlProtocol(self, didFailWithError: URLError(.unknown))
            return
        }
        do {
            let (response, data) = try handler(request)
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}
}
