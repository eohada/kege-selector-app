// Synthetic media only. No camera, microphone, or desktop permission is requested.
window.oristeraMedia = (() => {
    let room;
    let tracks = [];
    let timers = [];
    let audio;
    let received = new Map();
    let reconnects = 0;

    function videoTrack(label, color) {
        const canvas = document.createElement("canvas");
        canvas.width = 320;
        canvas.height = 180;
        const ctx = canvas.getContext("2d");
        let frame = 0;
        const draw = () => {
            ctx.fillStyle = color;
            ctx.fillRect(0, 0, canvas.width, canvas.height);
            ctx.fillStyle = "white";
            ctx.font = "20px sans-serif";
            ctx.fillText(label + " " + frame++, 12, 45);
        };
        draw();
        timers.push(setInterval(draw, 100));
        return canvas.captureStream(10).getVideoTracks()[0];
    }

    async function join(config) {
        received = new Map();
        room = new LivekitClient.Room({adaptiveStream: false, dynacast: false});
        room.on(LivekitClient.RoomEvent.TrackSubscribed, (track, publication) => {
            received.set(publication.trackSid, {track, source: publication.source});
        });
        room.on(LivekitClient.RoomEvent.TrackUnsubscribed, (_track, publication) => {
            received.delete(publication.trackSid);
        });
        room.on(LivekitClient.RoomEvent.Reconnected, () => { reconnects++; });
        await room.connect(config.url, config.token, {
            autoSubscribe: true,
            rtcConfig: {
                iceTransportPolicy: "relay",
                ...(config.turn ? {iceServers: [{urls: config.turn, username: config.username, credential: config.password}]} : {}),
            },
        });
        audio = new AudioContext();
        const oscillator = audio.createOscillator();
        const gain = audio.createGain();
        const destination = audio.createMediaStreamDestination();
        oscillator.frequency.value = config.screen ? 440 : 660;
        gain.gain.value = 0.02;
        oscillator.connect(gain).connect(destination);
        oscillator.start();
        await audio.resume();
        const camera = videoTrack("synthetic camera", "#245090");
        const microphone = destination.stream.getAudioTracks()[0];
        tracks.push(camera, microphone);
        await room.localParticipant.publishTrack(camera, {source: LivekitClient.Track.Source.Camera});
        await room.localParticipant.publishTrack(microphone, {source: LivekitClient.Track.Source.Microphone});
        if (config.screen) {
            const screen = videoTrack("synthetic screen", "#654090");
            tracks.push(screen);
            await room.localParticipant.publishTrack(screen, {source: LivekitClient.Track.Source.ScreenShare});
        }
    }

    async function stats() {
        const inbound = [];
        for (const {track, source} of received.values()) {
            const report = await track.getRTCStatsReport();
            if (!report) continue;
            report.forEach(item => {
                if (item.type === "inbound-rtp" && !item.isRemote) {
                    inbound.push({source, kind: item.kind || item.mediaType,
                        bytes: item.bytesReceived || 0, packets: item.packetsReceived || 0,
                        frames: item.framesDecoded || 0});
                }
            });
        }
        const pairs = [];
        const connections = [];
        for (const pc of window.oristeraPeerConnections || []) {
            connections.push({state: pc.connectionState, ice: pc.iceConnectionState, gathering: pc.iceGatheringState,
                policy: pc.getConfiguration().iceTransportPolicy,
                servers: (pc.getConfiguration().iceServers || []).flatMap(server => [server.urls].flat())
                    .map(url => String(url).match(/^(turns?|stuns?):(?:\/\/)?[^:?]+(?::(\d+))?/))
                    .filter(Boolean).map(match => match[1] + ":" + (match[2] || "default"))});
            if (pc.connectionState !== "connected") continue;
            const report = await pc.getStats();
            report.forEach(item => {
                if (item.type === "transport" && item.selectedCandidatePairId) {
                    const pair = report.get(item.selectedCandidatePairId);
                    const candidate = pair && report.get(pair.localCandidateId);
                    const remote = pair && report.get(pair.remoteCandidateId);
                    if (candidate) {
                        // Chromium can label a TURN-backed selected candidate as peer-reflexive.
                        const turn = /^turns?:/.test(candidate.url || "");
                        const relayed = candidate.candidateType === "relay" || (turn && !!candidate.relayProtocol);
                        pairs.push(relayed ? "relay" : candidate.candidateType);
                        Object.assign(connections[connections.length - 1], {
                            local: candidate.candidateType, remote: remote && remote.candidateType,
                            relayProtocol: candidate.relayProtocol, turn,
                        });
                    }
                }
            });
        }
        return {state: room && room.state, inbound, pairs, connections, reconnects};
    }

    async function leave() {
        if (room) await room.disconnect();
        for (const track of tracks) track.stop();
        for (const timer of timers) clearInterval(timer);
        if (audio) await audio.close();
        tracks = [];
        timers = [];
        room = null;
    }

    function dropSignal() {
        let closed = 0;
        for (const socket of window.oristeraWebSockets || []) {
            if (socket.readyState === WebSocket.OPEN) {
                socket.close(4001, "isolated QA");
                closed++;
            }
        }
        return closed;
    }

    return {join, stats, leave, dropSignal};
})();
