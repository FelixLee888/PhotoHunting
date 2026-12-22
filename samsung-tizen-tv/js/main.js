var DEFAULT_API_BASE = "http://192.168.50.115:8000/api";
var HOME_RECENT_LIMIT = 50;
var HOME_TRIP_LIMIT = 12;
var PLAYLIST_LIMIT = 120;
var SLIDESHOW_INTERVAL_MS = 7000;
var MAX_PLAYLIST_CACHE = 6;

var state = {
    apiBase: DEFAULT_API_BASE,
    apiBaseCandidates: [],
    apiBaseIndex: 0,
    home: null,
    homeLoading: true,
    homeError: "",
    focusRow: "hero",
    focusIndex: 0,
    viewerOpen: false,
    viewerLoading: false,
    viewerError: "",
    activePlaylist: null,
    activeSlideIndex: 0,
    autoPlay: true,
    imageFallback: false,
    lastBackdropUrl: "",
    preloadedViewerUrl: "",
    lastTripItems: null,
    lastPhotoItems: null,
    tripRowVersion: "",
    photoRowVersion: ""
};

function syncFocusClass(container, cardSelector, focusClass, focusIndex) {
    if (!container) {
        return;
    }
    var cards = container.querySelectorAll(cardSelector);
    for (var i = 0; i < cards.length; i += 1) {
        if (i === focusIndex) {
            cards[i].classList.add(focusClass);
        } else {
            cards[i].classList.remove(focusClass);
        }
    }
}

var dom = {};
var playlistCache = {};
var autoplayTimer = null;

function escapeHtml(value) {
    return String(value || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function queryParam(name) {
    var query = window.location.search || "";
    if (query.charAt(0) === "?") {
        query = query.substring(1);
    }
    var pairs = query.split("&");
    var i;
    var pair;
    for (i = 0; i < pairs.length; i += 1) {
        pair = pairs[i];
        if (!pair) {
            continue;
        }
        var parts = pair.split("=");
        if (decodeURIComponent(parts[0] || "") === name) {
            return decodeURIComponent((parts[1] || "").replace(/\+/g, " "));
        }
    }
    return "";
}

function normalizeApiBase(value) {
    var normalized = String(value || "").replace(/^\s+|\s+$/g, "");
    if (!normalized) {
        return "";
    }
    normalized = normalized.replace(/\/$/, "");
    if (/^https?:\/\/[^\/]+:800\/api$/i.test(normalized)) {
        normalized = normalized.replace(":800/api", ":8000/api");
    }
    if (/^https?:\/\/[^\/]+:800\//i.test(normalized) && normalized.indexOf(":8000/") === -1) {
        normalized = normalized.replace(":800/", ":8000/");
    }
    if (!/\/api$/i.test(normalized)) {
        normalized += "/api";
    }
    return normalized;
}

function buildApiBaseCandidates() {
    var candidates = [];
    var queryBase = normalizeApiBase(queryParam("api"));
    var defaultBase = normalizeApiBase(DEFAULT_API_BASE);
    if (queryBase) {
        candidates.push(queryBase);
    }
    if (defaultBase && candidates.indexOf(defaultBase) === -1) {
        candidates.push(defaultBase);
    }
    if (!candidates.length) {
        candidates.push(defaultBase);
    }
    return candidates;
}

function persistApiBase(value) {
    var normalized = normalizeApiBase(value);
    state.apiBase = normalized || normalizeApiBase(DEFAULT_API_BASE);
    try {
        localStorage.setItem("photohunting-tv-api-base", state.apiBase);
    } catch (error) {
        // Ignore localStorage issues on restricted runtimes.
    }
}

function readApiBase() {
    state.apiBaseCandidates = buildApiBaseCandidates();
    state.apiBaseIndex = 0;
    persistApiBase(state.apiBaseCandidates[0]);
    return state.apiBase;
}

function useNextApiBaseCandidate() {
    if (!state.apiBaseCandidates || state.apiBaseIndex >= state.apiBaseCandidates.length - 1) {
        return false;
    }
    state.apiBaseIndex += 1;
    persistApiBase(state.apiBaseCandidates[state.apiBaseIndex]);
    return true;
}

function apiOrigin() {
    return state.apiBase.replace(/\/api$/i, "");
}

function apiUrl(path) {
    return state.apiBase + path;
}

function mediaAssetUrl(path) {
    if (!path) {
        return "";
    }
    if (/^https?:\/\//i.test(path)) {
        return path;
    }
    if (path.charAt(0) === "/") {
        return apiOrigin() + path;
    }
    return apiOrigin() + "/" + path;
}

function mediaStreamUrl(mediaId) {
    return apiUrl("/media/" + encodeURIComponent(mediaId) + "/stream");
}

function formatDateLabel(value) {
    if (!value) {
        return "Recently added";
    }
    var parsed = new Date(value);
    if (isNaN(parsed.getTime())) {
        return "Recently added";
    }
    return parsed.toLocaleDateString(undefined, {
        day: "numeric",
        month: "short",
        year: "numeric"
    });
}

function formatCount(value, noun) {
    return Number(value || 0).toLocaleString() + " " + noun;
}

function heroTitle(photo, trip) {
    if (trip && trip.trip_name) {
        return trip.trip_name;
    }
    if (photo && photo.trip_name) {
        return photo.trip_name;
    }
    if (photo && (photo.place || photo.city || photo.country)) {
        return [photo.place, photo.city, photo.country].filter(Boolean).join(", ");
    }
    return (photo && (photo.caption || photo.filename)) || "Your photo library";
}

function heroSubtitle(photo, trip) {
    if (trip) {
        return formatCount(trip.count, "photos") + " • " + formatDateLabel(trip.latest_date);
    }
    if (photo && photo.trip_name) {
        return photo.trip_name + " • " + formatDateLabel(photo.date_taken);
    }
    return "Recently added • " + formatDateLabel(photo && photo.date_taken);
}

function getTripItems() {
    return (state.home && state.home.recent_trips) || [];
}

function getPhotoItems() {
    return (state.home && state.home.recent_photos) || [];
}

function getHeroActionCount() {
    return 2;
}

function availableRows() {
    var rows = ["hero"];
    if (getTripItems().length) {
        rows.push("trips");
    }
    if (getPhotoItems().length) {
        rows.push("photos");
    }
    return rows;
}

function clampFocus() {
    var rows = availableRows();
    if (rows.indexOf(state.focusRow) === -1) {
        state.focusRow = rows[0] || "hero";
        state.focusIndex = 0;
    }
    var maxIndex = 0;
    if (state.focusRow === "hero") {
        maxIndex = getHeroActionCount() - 1;
    } else if (state.focusRow === "trips") {
        maxIndex = Math.max(getTripItems().length - 1, 0);
    } else if (state.focusRow === "photos") {
        maxIndex = Math.max(getPhotoItems().length - 1, 0);
    }
    if (state.focusIndex > maxIndex) {
        state.focusIndex = maxIndex;
    }
    if (state.focusIndex < 0) {
        state.focusIndex = 0;
    }
}

function selectedTrip() {
    var trips = getTripItems();
    if (!trips.length) {
        return null;
    }
    if (state.focusRow === "trips") {
        return trips[state.focusIndex] || trips[0];
    }
    return trips[0];
}

function selectedPhoto() {
    var photos = getPhotoItems();
    if (!photos.length) {
        return null;
    }
    if (state.focusRow === "photos") {
        return photos[state.focusIndex] || photos[0];
    }
    return photos[0];
}

function heroPhoto() {
    var trip = selectedTrip();
    var photo = selectedPhoto();
    return (trip && trip.cover) || photo || (getPhotoItems()[0]) || (getTripItems()[0] && getTripItems()[0].cover) || null;
}

function setConnectionLabel(text) {
    dom.connectionLabel.textContent = text;
}

function renderHero() {
    var trip = selectedTrip();
    var photo = selectedPhoto();
    var primaryClass = "tv-primary-button";
    var secondaryClass = "tv-secondary-button";
    var primaryDisabled = "";
    var secondaryDisabled = "";
    if (state.focusRow === "hero" && state.focusIndex === 0) {
        primaryClass += " focused";
    }
    if (state.focusRow === "hero" && state.focusIndex === 1) {
        secondaryClass += " focused";
    }
    if (!getTripItems().length) {
        primaryDisabled = "disabled";
    }
    if (!getPhotoItems().length) {
        secondaryDisabled = "disabled";
    }
    dom.heroTitle.textContent = heroTitle(heroPhoto(), trip);
    dom.heroSubtitle.textContent = heroSubtitle(photo, trip);
    dom.heroActions.innerHTML = [
        '<button class="' + primaryClass + '" data-action="hero-trip" ' + primaryDisabled + '>Play latest trip</button>',
        '<button class="' + secondaryClass + '" data-action="hero-recent" ' + secondaryDisabled + '>Play recent photos</button>'
    ].join("");
}

function buildTripCard(trip, index) {
    var media = trip.cover;
    var image = "";
    if (media && media.thumbnail_url) {
        image = '<img class="tv-trip-image" src="' + escapeHtml(mediaAssetUrl(media.thumbnail_url)) + '" alt="' + escapeHtml(trip.trip_name) + '" />';
    } else {
        image = '<div class="tv-trip-image tv-trip-placeholder" aria-hidden="true">' + escapeHtml(trip.trip_name.charAt(0)) + '</div>';
    }
    return [
        '<button class="tv-trip-card" data-row="trips" data-index="' + index + '">',
        image,
        '<div class="tv-trip-overlay"></div>',
        '<div class="tv-trip-meta">',
        '<strong>' + escapeHtml(trip.trip_name) + '</strong>',
        '<span>' + formatCount(trip.count, "photos") + '</span>',
        '</div>',
        '</button>'
    ].join("");
}

function buildPhotoCard(photo, index) {
    var image = "";
    if (photo.thumbnail_url) {
        image = '<img class="tv-photo-image" src="' + escapeHtml(mediaAssetUrl(photo.thumbnail_url)) + '" alt="' + escapeHtml(photo.caption || photo.filename) + '" />';
    } else {
        image = '<div class="tv-photo-image tv-photo-placeholder" aria-hidden="true">' + escapeHtml((photo.filename || "P").charAt(0)) + '</div>';
    }
    return [
        '<button class="tv-photo-card" data-row="photos" data-index="' + index + '">',
        image,
        '<div class="tv-photo-meta">',
        '<strong>' + escapeHtml(photo.trip_name || photo.place || photo.filename || "Photo") + '</strong>',
        '<span>' + escapeHtml(formatDateLabel(photo.date_taken)) + '</span>',
        '</button>'
    ].join("");
}

function renderTripRow() {
    var trips = getTripItems();
    if (trips.length) {
        if (dom.tripCountLabel.textContent !== formatCount(trips.length, "available")) {
            dom.tripCountLabel.textContent = formatCount(trips.length, "available");
        }
    } else if (state.homeLoading) {
        dom.tripCountLabel.textContent = "Loading…";
    } else {
        dom.tripCountLabel.textContent = "No trips ready yet";
    }
    if (state.homeLoading) {
        if (state.tripRowVersion === "loaded") {
            return;
        }
        state.tripRowVersion = "loading";
        dom.tripRow.innerHTML = [0, 1, 2, 3].map(function (index) {
            return '<div class="tv-card-skeleton trip" aria-hidden="true" data-skeleton="' + index + '"></div>';
        }).join("");
        return;
    }
    if (!trips.length) {
        if (state.tripRowVersion === "empty") {
            return;
        }
        state.tripRowVersion = "empty";
        dom.tripRow.innerHTML = '<div class="tv-card-skeleton trip"><span>No trips yet</span></div>';
        return;
    }
    // Rebuild only when the data set changes. Moving the focus left/right
    // just toggles a class on the two affected cards instead of re-rendering
    // every <img>, which would force the TV to re-decode on each key repeat.
    if (state.tripRowVersion !== "loaded" || state.lastTripItems !== trips) {
        state.tripRowVersion = "loaded";
        state.lastTripItems = trips;
        dom.tripRow.innerHTML = trips.map(buildTripCard).join("");
    }
    syncFocusClass(dom.tripRow, "tv-trip-card", "focused",
        state.focusRow === "trips" ? state.focusIndex : -1);
}

function renderPhotoRow() {
    var photos = getPhotoItems();
    if (photos.length) {
        dom.photoCountLabel.textContent = formatCount(photos.length, "photos ready");
    } else {
        dom.photoCountLabel.textContent = "No photos ready yet";
    }
    if (state.homeLoading) {
        dom.photoRow.innerHTML = Array.apply(null, Array(8)).map(function (_, index) {
            return '<div class="tv-card-skeleton photo" aria-hidden="true" data-skeleton="' + index + '"></div>';
        }).join("");
        return;
    }
    if (!photos.length) {
        dom.photoRow.innerHTML = '<div class="tv-card-skeleton photo"><span>No photos yet</span></div>';
        return;
    }
    if (state.photoRowVersion !== "loaded" || state.lastPhotoItems !== photos) {
        state.photoRowVersion = "loaded";
        state.lastPhotoItems = photos;
        dom.photoRow.innerHTML = photos.map(buildPhotoCard).join("");
    }
    syncFocusClass(dom.photoRow, "tv-photo-card", "focused",
        state.focusRow === "photos" ? state.focusIndex : -1);
}

function renderHomeError() {
    if (state.homeError) {
        dom.homeError.textContent = state.homeError;
        dom.homeError.classList.remove("hidden");
    } else {
        dom.homeError.textContent = "";
        dom.homeError.classList.add("hidden");
    }
}

function renderBackdrop() {
    var photo = null;
    var backdropUrl = "";
    var targetClass = "tv-backdrop-image";
    if (state.viewerOpen && activeSlide()) {
        photo = activeSlide();
    } else {
        photo = heroPhoto();
        targetClass = "tv-backdrop-image preview-fullscreen";
    }
    if (photo) {
        if (!state.viewerOpen && photo.id) {
            backdropUrl = mediaStreamUrl(photo.id);
        } else if (photo.thumbnail_url) {
            backdropUrl = mediaAssetUrl(photo.thumbnail_url);
        }
    }
    // Avoid rewriting src/class on every render — a redundant src swap
    // triggers a fresh decode on the TV, which is the main frame cost.
    if (!backdropUrl) {
        if (state.lastBackdropUrl) {
            state.lastBackdropUrl = "";
            dom.backdropImage.removeAttribute("src");
            dom.backdropImage.className = "tv-backdrop-image";
            dom.backdropImage.classList.add("hidden");
        }
        return;
    }
    if (backdropUrl === state.lastBackdropUrl) {
        if (dom.backdropImage.className !== targetClass) {
            dom.backdropImage.className = targetClass;
        }
        return;
    }
    state.lastBackdropUrl = backdropUrl;
    dom.backdropImage.className = targetClass;
    dom.backdropImage.src = backdropUrl;
    dom.backdropImage.classList.remove("hidden");
}

function activeSlide() {
    if (!state.activePlaylist || !state.activePlaylist.items || !state.activePlaylist.items.length) {
        return null;
    }
    return state.activePlaylist.items[state.activeSlideIndex] || state.activePlaylist.items[0];
}

function setHidden(node, hidden) {
    if (!node) {
        return;
    }
    if (hidden) {
        node.classList.add("hidden");
    } else {
        node.classList.remove("hidden");
    }
}

function setClassState(node, className, enabled) {
    if (!node) {
        return;
    }
    if (enabled) {
        node.classList.add(className);
    } else {
        node.classList.remove(className);
    }
}

function preloadViewerImage(url) {
    if (!url || url === state.preloadedViewerUrl) {
        return;
    }
    state.preloadedViewerUrl = url;
    var img = new Image();
    img.onload = function () {
        state.preloadedViewerUrl = url;
    };
    img.onerror = function () {
        state.preloadedViewerUrl = "";
    };
    img.src = url;
}

function scheduleViewerPreload() {
    if (!state.activePlaylist || !state.activePlaylist.items.length) {
        return;
    }
    var nextIndex = state.activeSlideIndex + 1;
    if (nextIndex >= state.activePlaylist.items.length) {
        nextIndex = 0;
    }
    var slide = state.activePlaylist.items[nextIndex];
    if (slide && slide.id) {
        preloadViewerImage(mediaStreamUrl(slide.id));
    }
}

function renderViewer() {
    setHidden(dom.viewer, !state.viewerOpen);
    setHidden(dom.homeView, state.viewerOpen);
    if (!state.viewerOpen) {
        stopAutoplay();
        return;
    }

    dom.viewerError.textContent = state.viewerError || "";
    setHidden(dom.viewerError, !state.viewerError);
    setHidden(dom.viewerLoadingState, !state.viewerLoading);

    var slide = activeSlide();
    var showStage = !!slide && !state.viewerLoading;
    setHidden(dom.viewerStage, !showStage);
    setHidden(dom.viewerOverlay, !showStage);
    setHidden(dom.viewerControls, !showStage);

    if (!showStage) {
        syncAutoplay();
        return;
    }

    var title = slide.trip_name || slide.caption || slide.filename || "Photo";
    var subtitle = (state.activePlaylist && state.activePlaylist.subtitle) || formatDateLabel(slide.date_taken);
    dom.viewerEyebrow.textContent = (state.activePlaylist && state.activePlaylist.title) || "Playlist";
    dom.viewerTitle.textContent = title;
    dom.viewerSubtitle.textContent = subtitle;
    dom.viewerPosition.textContent = (state.activeSlideIndex + 1) + " / " + ((state.activePlaylist && state.activePlaylist.total_count) || state.activePlaylist.items.length);
    if (state.autoPlay) {
        dom.viewerTogglePlay.textContent = "Pause";
    } else {
        dom.viewerTogglePlay.textContent = "Play";
    }
    setClassState(dom.viewerTogglePlay, "active", !!state.autoPlay);
    dom.viewerImage.alt = title;
    if (state.imageFallback && slide.thumbnail_url) {
        dom.viewerImage.src = mediaAssetUrl(slide.thumbnail_url);
    } else {
        dom.viewerImage.src = mediaStreamUrl(slide.id);
    }
    scheduleViewerPreload();

    syncAutoplay();
}

function render() {
    clampFocus();
    renderBackdrop();
    renderHero();
    renderTripRow();
    renderPhotoRow();
    renderHomeError();
    renderViewer();
}

function stopAutoplay() {
    if (autoplayTimer) {
        window.clearInterval(autoplayTimer);
        autoplayTimer = null;
    }
}

function syncAutoplay() {
    stopAutoplay();
    if (!state.viewerOpen || !state.autoPlay || !activeSlide() || document.hidden) {
        return;
    }
    autoplayTimer = window.setInterval(function () {
        advanceSlide(1);
    }, SLIDESHOW_INTERVAL_MS);
}

function fetchJson(url) {
    return new Promise(function (resolve, reject) {
        var request = new XMLHttpRequest();
        var timedOut = false;
        var timer = null;
        var responseText = "";

        function cleanup() {
            if (timer) {
                window.clearTimeout(timer);
                timer = null;
            }
        }

        function normalizeJsonText(text) {
            var normalized = String(text || "");
            var firstObject;
            var firstArray;
            var start = -1;
            var end = -1;

            normalized = normalized.replace(/^\uFEFF/, "").replace(/\u0000/g, "").replace(/^\s+/, "");
            firstObject = normalized.indexOf("{");
            firstArray = normalized.indexOf("[");

            if (firstObject === -1) {
                start = firstArray;
            } else if (firstArray === -1) {
                start = firstObject;
            } else {
                start = Math.min(firstObject, firstArray);
            }

            end = Math.max(normalized.lastIndexOf("}"), normalized.lastIndexOf("]"));
            if (start > 0 && end >= start) {
                normalized = normalized.substring(start, end + 1);
            }
            return normalized;
        }

        request.open("GET", url, true);
        request.setRequestHeader("Accept", "application/json");
        if (request.overrideMimeType) {
            request.overrideMimeType("application/json; charset=utf-8");
        }

        request.onreadystatechange = function () {
            if (request.readyState !== 4 || timedOut) {
                return;
            }
            cleanup();
            if (request.status >= 200 && request.status < 300) {
                try {
                    responseText = normalizeJsonText(request.responseText);
                    resolve(JSON.parse(responseText));
                } catch (error) {
                    if (responseText && responseText.charAt(0) === "<") {
                        reject(new Error("Server returned HTML instead of JSON"));
                        return;
                    }
                    reject(new Error("Invalid JSON response"));
                }
                return;
            }
            if (request.status === 0) {
                reject(new Error("Network request blocked or unavailable"));
                return;
            }
            reject(new Error("Request failed with " + request.status));
        };

        request.onerror = function () {
            if (timedOut) {
                return;
            }
            cleanup();
            reject(new Error("Network request failed"));
        };

        request.onabort = function () {
            cleanup();
            reject(new Error("Network request aborted"));
        };

        timer = window.setTimeout(function () {
            timedOut = true;
            request.abort();
            reject(new Error("Network request timed out"));
        }, 12000);

        try {
            request.send();
        } catch (error) {
            cleanup();
            reject(new Error(error && error.message ? error.message : "Unable to start network request"));
        }
    });
}

function fetchTVHome() {
    var url = apiUrl("/tv/home?recent_limit=" + HOME_RECENT_LIMIT + "&trip_limit=" + HOME_TRIP_LIMIT + "&analysis_status=completed");
    return fetchJson(url);
}

function fetchTVPlaylist(kind, tripName) {
    var endpoint = "";
    if (kind === "trip" && tripName) {
        endpoint = apiUrl("/tv/playlists/trips/" + encodeURIComponent(tripName));
    } else {
        endpoint = apiUrl("/tv/playlists/recent");
    }
    return fetchJson(endpoint + "?limit=" + PLAYLIST_LIMIT + "&analysis_status=completed");
}

function loadHome() {
    state.homeLoading = true;
    state.homeError = "";
    setConnectionLabel("Connecting to " + state.apiBase.replace(/^https?:\/\//, ""));
    render();

    fetchTVHome().then(function (payload) {
        state.home = payload;
        state.homeLoading = false;
        state.homeError = "";
        setConnectionLabel("AI-ready library connected");
        if (getTripItems().length) {
            state.focusRow = "trips";
            state.focusIndex = 0;
        } else if (getPhotoItems().length) {
            state.focusRow = "photos";
            state.focusIndex = 0;
        } else {
            state.focusRow = "hero";
            state.focusIndex = 0;
        }
        render();
    }).catch(function (error) {
        if (useNextApiBaseCandidate()) {
            setConnectionLabel("Retrying " + state.apiBase.replace(/^https?:\/\//, ""));
            loadHome();
            return;
        }
        var errorMessage = "Unable to load Photo Hunting TV.";
        state.homeLoading = false;
        if (error && error.message) {
            errorMessage = error.message;
        }
        state.homeError = errorMessage;
        setConnectionLabel("Unable to reach " + state.apiBase.replace(/^https?:\/\//, "") + " (" + errorMessage + ")");
        render();
    });
}

function openPlaylist(kind, startIndex, tripName) {
    var cacheKey = "recent";
    if (kind === "trip" && tripName) {
        cacheKey = "trip:" + tripName;
    }
    state.viewerOpen = true;
    state.viewerLoading = true;
    state.viewerError = "";
    state.activePlaylist = null;
    state.activeSlideIndex = startIndex || 0;
    state.autoPlay = true;
    state.imageFallback = false;
    state.preloadedViewerUrl = "";
    render();

    if (playlistCache[cacheKey]) {
        state.activePlaylist = playlistCache[cacheKey];
        state.activeSlideIndex = Math.min(startIndex || 0, Math.max(state.activePlaylist.items.length - 1, 0));
        state.viewerLoading = false;
        render();
        return;
    }

    fetchTVPlaylist(kind, tripName).then(function (playlist) {
        playlistCache[cacheKey] = playlist;
        // Cap the cache so browsing many trips does not accumulate full
        // playlists in memory on a TV with a limited heap.
        if (Object.keys(playlistCache).length > MAX_PLAYLIST_CACHE) {
            delete playlistCache["recent"];
        }
        state.activePlaylist = playlist;
        state.activeSlideIndex = Math.min(startIndex || 0, Math.max(playlist.items.length - 1, 0));
        state.viewerLoading = false;
        render();
    }).catch(function (error) {
        var errorMessage = "Unable to open playlist.";
        state.viewerLoading = false;
        if (error && error.message) {
            errorMessage = error.message;
        }
        state.viewerError = errorMessage;
        render();
    });
}

function closeViewer() {
    state.viewerOpen = false;
    state.viewerLoading = false;
    state.viewerError = "";
    state.activePlaylist = null;
    state.activeSlideIndex = 0;
    state.autoPlay = true;
    state.imageFallback = false;
    render();
}

function advanceSlide(direction) {
    if (!state.activePlaylist || !state.activePlaylist.items.length) {
        return;
    }
    state.imageFallback = false;
    state.activeSlideIndex += direction;
    if (state.activeSlideIndex < 0) {
        state.activeSlideIndex = state.activePlaylist.items.length - 1;
    }
    if (state.activeSlideIndex >= state.activePlaylist.items.length) {
        state.activeSlideIndex = 0;
    }
    render();
}

function handleHeroAction(index) {
    if (index === 0 && getTripItems().length) {
        openPlaylist("trip", 0, getTripItems()[0].trip_name);
    }
    if (index === 1 && getPhotoItems().length) {
        openPlaylist("recent", 0);
    }
}

function activateFocusedItem() {
    if (state.focusRow === "hero") {
        handleHeroAction(state.focusIndex);
        return;
    }
    if (state.focusRow === "trips") {
        var trip = getTripItems()[state.focusIndex];
        if (trip) {
            openPlaylist("trip", 0, trip.trip_name);
        }
        return;
    }
    if (state.focusRow === "photos") {
        var photo = getPhotoItems()[state.focusIndex];
        if (photo) {
            openPlaylist("recent", state.focusIndex);
        }
    }
}

function moveRow(delta) {
    var rows = availableRows();
    var rowIndex = rows.indexOf(state.focusRow);
    if (rowIndex === -1) {
        rowIndex = 0;
    }
    var nextRow = rows[Math.max(0, Math.min(rowIndex + delta, rows.length - 1))];
    if (nextRow !== state.focusRow) {
        state.focusRow = nextRow;
        state.focusIndex = 0;
        render();
    }
}

function moveColumn(delta) {
    var maxIndex = 0;
    if (state.focusRow === "hero") {
        maxIndex = getHeroActionCount() - 1;
    } else if (state.focusRow === "trips") {
        maxIndex = Math.max(getTripItems().length - 1, 0);
    } else if (state.focusRow === "photos") {
        maxIndex = Math.max(getPhotoItems().length - 1, 0);
    }
    state.focusIndex = Math.max(0, Math.min(state.focusIndex + delta, maxIndex));
    render();
}

function registerTvKeys() {
    if (!window.tizen || !tizen.tvinputdevice) {
        return;
    }
    ["MediaPlayPause", "MediaPlay", "MediaPause"].forEach(function (keyName) {
        try {
            tizen.tvinputdevice.registerKey(keyName);
        } catch (error) {
            console.log("Unable to register key", keyName, error);
        }
    });
}

function handleKeyDown(event) {
    var code = event.keyCode;
    if (state.viewerOpen) {
        if (code === 37) {
            event.preventDefault();
            advanceSlide(-1);
            return;
        }
        if (code === 39) {
            event.preventDefault();
            advanceSlide(1);
            return;
        }
        if (code === 13 || code === 32 || code === 415) {
            event.preventDefault();
            state.autoPlay = !state.autoPlay;
            render();
            return;
        }
        if (code === 10009 || code === 27 || code === 8) {
            event.preventDefault();
            closeViewer();
            return;
        }
        return;
    }

    if (code === 38) {
        event.preventDefault();
        moveRow(-1);
        return;
    }
    if (code === 40) {
        event.preventDefault();
        moveRow(1);
        return;
    }
    if (code === 37) {
        event.preventDefault();
        moveColumn(-1);
        return;
    }
    if (code === 39) {
        event.preventDefault();
        moveColumn(1);
        return;
    }
    if (code === 13 || code === 32) {
        event.preventDefault();
        activateFocusedItem();
        return;
    }
    if (code === 10009) {
        event.preventDefault();
        if (window.tizen && tizen.application) {
            tizen.application.getCurrentApplication().exit();
        }
    }
}

function handleClick(event) {
    var actionNode = findClosestByAttribute(event.target, "data-action");
    if (actionNode) {
        var action = actionNode.getAttribute("data-action");
        if (action === "hero-trip") {
            state.focusRow = "hero";
            state.focusIndex = 0;
            render();
            handleHeroAction(0);
        }
        if (action === "hero-recent") {
            state.focusRow = "hero";
            state.focusIndex = 1;
            render();
            handleHeroAction(1);
        }
        if (action === "viewer-close") {
            closeViewer();
        }
        if (action === "viewer-prev") {
            advanceSlide(-1);
        }
        if (action === "viewer-next") {
            advanceSlide(1);
        }
        if (action === "viewer-toggle-play") {
            state.autoPlay = !state.autoPlay;
            render();
        }
        return;
    }

    var rowNode = findClosestByAttribute(event.target, "data-row");
    if (!rowNode) {
        return;
    }
    var row = rowNode.getAttribute("data-row");
    var index = Number(rowNode.getAttribute("data-index") || "0");
    if (row === "trips") {
        state.focusRow = "trips";
        state.focusIndex = index;
        render();
        var trip = getTripItems()[index];
        if (trip) {
            openPlaylist("trip", 0, trip.trip_name);
        }
        return;
    }
    if (row === "photos") {
        state.focusRow = "photos";
        state.focusIndex = index;
        render();
        openPlaylist("recent", index);
    }
}

function cacheDom() {
    dom.backdropImage = document.getElementById("backdropImage");
    dom.connectionLabel = document.getElementById("connectionLabel");
    dom.homeView = document.getElementById("homeView");
    dom.heroTitle = document.getElementById("heroTitle");
    dom.heroSubtitle = document.getElementById("heroSubtitle");
    dom.heroActions = document.getElementById("heroActions");
    dom.homeError = document.getElementById("homeError");
    dom.tripCountLabel = document.getElementById("tripCountLabel");
    dom.tripRow = document.getElementById("tripRow");
    dom.photoCountLabel = document.getElementById("photoCountLabel");
    dom.photoRow = document.getElementById("photoRow");
    dom.viewer = document.getElementById("viewer");
    dom.viewerClose = document.getElementById("viewerClose");
    dom.viewerLoadingState = document.getElementById("viewerLoadingState");
    dom.viewerError = document.getElementById("viewerError");
    dom.viewerStage = document.getElementById("viewerStage");
    dom.viewerImage = document.getElementById("viewerImage");
    dom.viewerOverlay = document.getElementById("viewerOverlay");
    dom.viewerEyebrow = document.getElementById("viewerEyebrow");
    dom.viewerTitle = document.getElementById("viewerTitle");
    dom.viewerSubtitle = document.getElementById("viewerSubtitle");
    dom.viewerPosition = document.getElementById("viewerPosition");
    dom.viewerTogglePlay = document.getElementById("viewerTogglePlay");
    dom.viewerControls = document.getElementById("viewerControls");
}

function bindEvents() {
    document.addEventListener("keydown", handleKeyDown);
    document.addEventListener("click", handleClick);
    document.addEventListener("visibilitychange", function () {
        syncAutoplay();
    });
    dom.viewerImage.addEventListener("error", function () {
        if (!state.imageFallback) {
            state.imageFallback = true;
            render();
        }
    });
}

function findClosestByAttribute(node, attributeName) {
    while (node && node !== document.body) {
        if (node.getAttribute && node.getAttribute(attributeName) !== null) {
            return node;
        }
        node = node.parentNode;
    }
    return null;
}

function init() {
    state.apiBase = readApiBase();
    cacheDom();
    bindEvents();
    registerTvKeys();
    render();
    loadHome();
}

window.onload = init;
