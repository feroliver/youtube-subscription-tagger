// Páginas de videos (Favoritos, News y Por tag): agrupar, ordenar, filtrar por duración,
// reproducir todo como lista de YouTube, marca de visto (Favoritos) y atajos de teclado.
(function () {
    const dataNode = document.getElementById('favorites-videos-data');
    if (!dataNode) return;

    let videos = [];
    try {
        videos = JSON.parse(dataNode.textContent || '[]');
    } catch (error) {
        console.error('No se pudo leer la lista de videos', error);
    }

    const $ = (id) => document.getElementById(id);
    const mode = dataNode.dataset.mode;
    const isFavorites = mode === 'favorites';
    const placeholderSrc = dataNode.dataset.placeholder || '';
    const viewButtons = Array.from(document.querySelectorAll('.favorites-view-button'));
    const results = $('favorites-results');
    const summary = $('videos-summary');
    const showSeenToggle = $('show-seen-toggle');
    const markAllButton = $('mark-all-seen-button');
    const playAllButton = $('play-all-button');
    const durationFilter = $('duration-filter');
    const updateStatus = $('update-status');
    const followup = $('playlist-followup');
    const navBadge = $('favorites-unseen-count');

    // YouTube arma una lista temporal con hasta 50 videos pasados por la dirección
    const PLAYLIST_LIMIT = 50;
    const SHORT_SECONDS = 180;
    const LONG_SECONDS = 1200;

    let viewMode = 'channel';
    let orderedIds = [];      // orden en pantalla, para los atajos y la lista de reproducción
    let currentIndex = -1;    // video marcado con j/k
    let pendingSeen = null;   // marcas hechas mientras se buscan videos nuevos
    let lastPlaylist = [];

    try {
        const savedDuration = localStorage.getItem('video-duration');
        if (savedDuration && durationFilter?.querySelector(`option[value="${savedDuration}"]`)) {
            durationFilter.value = savedDuration;
        }
    } catch (e) { /* sin localStorage */ }

    const parseDate = (video) => new Date(video.published_at || 0);

    function escapeHtml(text) {
        return String(text ?? '')
            .replaceAll('&', '&amp;')
            .replaceAll('<', '&lt;')
            .replaceAll('>', '&gt;')
            .replaceAll('"', '&quot;')
            .replaceAll("'", '&#39;');
    }

    // "hace 3 h · jue 27/11 10:30"
    function formatDate(iso) {
        const date = new Date(iso);
        if (Number.isNaN(date.getTime())) return '';
        const minutes = Math.round((Date.now() - date.getTime()) / 60000);
        let ago;
        if (minutes < 60) ago = `hace ${Math.max(minutes, 1)} min`;
        else if (minutes < 48 * 60) ago = `hace ${Math.round(minutes / 60)} h`;
        else ago = `hace ${Math.round(minutes / 1440)} días`;
        const absolute = date.toLocaleString('es-AR', {
            weekday: 'short', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'
        });
        return `${ago} · ${absolute}`;
    }

    function setUpdateStatus(text, kind) {
        if (!updateStatus) return;
        updateStatus.textContent = text || '';
        updateStatus.className = `update-status ${kind || ''}`;
        updateStatus.hidden = !text;
    }

    // --- Qué se ve ---------------------------------------------------------

    function passesDuration(video) {
        const seconds = video.duration_seconds;
        const filter = durationFilter?.value || 'todas';
        if (filter === 'todas' || !seconds) return true;  // sin dato (vivos, estrenos): se muestran
        if (filter === 'sin-cortos') return seconds >= SHORT_SECONDS;
        if (filter === 'largos') return seconds > LONG_SECONDS;
        return true;
    }

    function visibleVideos() {
        return videos.filter(video =>
            (!isFavorites || showSeenToggle?.checked || !video.seen) && passesDuration(video));
    }

    function buildSections(list) {
        const byNewest = (a, b) => parseDate(b) - parseDate(a);
        if (viewMode === 'date_desc') return [{ title: null, videos: [...list].sort(byNewest) }];
        if (viewMode === 'date_asc') return [{ title: null, videos: [...list].sort((a, b) => parseDate(a) - parseDate(b)) }];
        if (viewMode === 'last_7_days') {
            const threshold = Date.now() - 7 * 86400000;
            return [{ title: null, videos: list.filter(video => parseDate(video).getTime() >= threshold).sort(byNewest) }];
        }
        const groups = new Map();
        list.forEach(video => {
            const channel = video.channel_title || 'Sin canal';
            if (!groups.has(channel)) groups.set(channel, []);
            groups.get(channel).push(video);
        });
        return Array.from(groups.entries())
            .sort((a, b) => a[0].localeCompare(b[0], 'es', { sensitivity: 'base' }))
            .map(([title, items]) => ({ title, videos: items.sort(byNewest) }));
    }

    function renderVideo(video, showChannel) {
        const seenButton = isFavorites
            ? `<button type="button" class="btn btn-small seen-toggle" data-video-id="${escapeHtml(video.video_id)}">${video.seen ? 'Marcar sin ver' : '✓ Visto'}</button>`
            : '';
        return `
            <li class="favorites-video-item${video.seen ? ' is-seen' : ''}" data-video-id="${escapeHtml(video.video_id)}">
                <a href="${escapeHtml(video.video_url)}" target="_blank" rel="noopener noreferrer" class="video-open" tabindex="-1" aria-hidden="true">
                    <img src="${escapeHtml(video.thumbnail_url || placeholderSrc)}" alt="" class="favorites-thumbnail" loading="lazy">
                    ${video.duration_text ? `<span class="video-duration">${escapeHtml(video.duration_text)}</span>` : ''}
                </a>
                <div class="favorites-video-meta">
                    <a href="${escapeHtml(video.video_url)}" target="_blank" rel="noopener noreferrer" class="video-open">${escapeHtml(video.title)}</a>
                    <p>${showChannel ? `<strong>${escapeHtml(video.channel_title)}</strong> · ` : ''}${escapeHtml(formatDate(video.published_at))}</p>
                </div>
                ${seenButton}
            </li>`;
    }

    function updateSummary(shown) {
        const channels = new Set(videos.map(video => video.channel_id)).size;
        const hiddenByDuration = videos.filter(video => !passesDuration(video)).length;
        let text;
        if (isFavorites) {
            const unseen = videos.filter(video => !video.seen).length;
            text = `${unseen} sin ver de ${videos.length} videos, en ${channels} canales.`;
            if (showSeenToggle) {
                showSeenToggle.parentElement.lastChild.textContent = ` Mostrar vistos (${videos.length - unseen})`;
            }
            if (markAllButton) markAllButton.disabled = unseen === 0;
            if (navBadge) {
                navBadge.textContent = String(unseen);
                navBadge.hidden = unseen === 0;
            }
        } else {
            text = `${videos.length} videos en ${channels} canales.`;
        }
        if (hiddenByDuration) text += ` ${hiddenByDuration} ocultos por duración.`;
        if (summary) summary.textContent = text;
        if (playAllButton) {
            playAllButton.disabled = shown === 0;
            playAllButton.textContent = shown > PLAYLIST_LIMIT
                ? `▶ Reproducir los primeros ${PLAYLIST_LIMIT}`
                : `▶ Reproducir todo (${shown})`;
        }
    }

    function render() {
        const sections = buildSections(visibleVideos()).filter(section => section.videos.length);
        orderedIds = sections.flatMap(section => section.videos.map(video => video.video_id));
        updateSummary(orderedIds.length);

        if (!sections.length) {
            let message = results.dataset.emptyMessage || 'No hay videos para mostrar.';
            if (videos.length && isFavorites && !showSeenToggle?.checked && videos.every(v => v.seen)) {
                message = 'Ya viste todos los videos nuevos. 🎉';
            } else if (videos.length) {
                message = 'Ningún video coincide con el filtro de duración.';
            }
            results.innerHTML = `<p class="empty-state">${escapeHtml(message)}</p>`;
            currentIndex = -1;
            return;
        }
        results.innerHTML = sections.map(section => `
            <section class="favorites-channel-group">
                ${section.title ? `<h2>${escapeHtml(section.title)} <span>(${section.videos.length})</span></h2>` : ''}
                <ul class="favorites-video-list">
                    ${section.videos.map(video => renderVideo(video, !section.title)).join('')}
                </ul>
            </section>
        `).join('');
        if (currentIndex >= orderedIds.length) currentIndex = orderedIds.length - 1;
        highlightCurrent(false);
    }

    // --- Visto ---------------------------------------------------------------

    async function setSeen(ids, seen) {
        if (!isFavorites || !ids.length) return;
        const wanted = new Set(ids);
        videos.forEach(video => { if (wanted.has(video.video_id)) video.seen = seen; });
        if (pendingSeen) ids.forEach(id => pendingSeen.set(id, seen));
        render();
        try {
            const response = await fetch('/api/videos/visto', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ video_ids: ids, seen }),
                keepalive: true  // que se guarde aunque se esté abriendo otra pestaña
            });
            if (!response.ok) throw new Error(`Error ${response.status}`);
        } catch (error) {
            console.error('No se pudo guardar la marca de visto', error);
        }
    }

    function openVideo(videoId) {
        const video = videos.find(v => v.video_id === videoId);
        if (!video) return;
        window.open(video.video_url, '_blank', 'noopener');
        if (isFavorites && !video.seen) setTimeout(() => setSeen([videoId], true), 300);
    }

    results.addEventListener('click', (event) => {
        const toggle = event.target.closest('.seen-toggle');
        if (toggle) {
            const video = videos.find(v => v.video_id === toggle.dataset.videoId);
            if (video) setSeen([video.video_id], !video.seen);
            return;
        }
        // Abrir un video desde el link lo marca como visto (con un instante para que se abra)
        const link = event.target.closest('.video-open');
        if (link && isFavorites) {
            const id = link.closest('.favorites-video-item')?.dataset.videoId;
            const video = videos.find(v => v.video_id === id);
            if (video && !video.seen) setTimeout(() => setSeen([id], true), 300);
        }
    });

    markAllButton?.addEventListener('click', () => {
        setSeen(videos.filter(video => !video.seen).map(video => video.video_id), true);
    });
    showSeenToggle?.addEventListener('change', render);

    durationFilter?.addEventListener('change', () => {
        try { localStorage.setItem('video-duration', durationFilter.value); } catch (e) { /* ignorar */ }
        render();
    });

    viewButtons.forEach(button => {
        button.addEventListener('click', () => {
            viewButtons.forEach(other => other.classList.toggle('active', other === button));
            viewMode = button.dataset.view;
            currentIndex = -1;
            render();
        });
    });

    // --- Reproducir todo -----------------------------------------------------

    function playAll() {
        lastPlaylist = orderedIds.slice(0, PLAYLIST_LIMIT);
        if (!lastPlaylist.length) return;
        window.open(`https://www.youtube.com/watch_videos?video_ids=${lastPlaylist.join(',')}`, '_blank', 'noopener');
        const unseenInList = lastPlaylist.filter(id => !videos.find(v => v.video_id === id)?.seen);
        if (isFavorites && followup && unseenInList.length) {
            $('playlist-followup-text').textContent =
                `Se abrió una lista con ${lastPlaylist.length} videos. ¿Los marco como vistos?`;
            followup.hidden = false;
        }
    }

    playAllButton?.addEventListener('click', playAll);
    $('playlist-mark-seen')?.addEventListener('click', () => {
        setSeen(lastPlaylist, true);
        followup.hidden = true;
    });
    $('playlist-dismiss')?.addEventListener('click', () => { followup.hidden = true; });

    // --- Atajos de teclado ---------------------------------------------------

    function itemElement(index) {
        const id = orderedIds[index];
        return id ? results.querySelector(`.favorites-video-item[data-video-id="${CSS.escape(id)}"]`) : null;
    }

    function highlightCurrent(scroll = true) {
        results.querySelectorAll('.favorites-video-item.is-current').forEach(el => el.classList.remove('is-current'));
        const element = itemElement(currentIndex);
        if (!element) return;
        element.classList.add('is-current');
        if (scroll) element.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }

    document.addEventListener('keydown', (event) => {
        if (event.ctrlKey || event.metaKey || event.altKey) return;
        const target = event.target instanceof Element ? event.target : null;
        if (target?.closest('input, textarea, select, [contenteditable="true"]')) return;
        const key = event.key.toLowerCase();
        // Enter sobre un botón o link hace lo suyo, no abre el video marcado
        if (key === 'enter' && target?.closest('button, a')) return;
        if (key === 'j' || key === 'k') {
            if (!orderedIds.length) return;
            event.preventDefault();
            const step = key === 'j' ? 1 : -1;
            currentIndex = currentIndex < 0 ? 0 : Math.min(Math.max(currentIndex + step, 0), orderedIds.length - 1);
            highlightCurrent();
        } else if ((key === 'o' || key === 'enter') && currentIndex >= 0) {
            event.preventDefault();
            openVideo(orderedIds[currentIndex]);
        } else if (key === 'v' && isFavorites && currentIndex >= 0) {
            event.preventDefault();
            const id = orderedIds[currentIndex];
            const video = videos.find(v => v.video_id === id);
            if (!video) return;
            // Al marcar visto, el video se oculta: el siguiente queda en la misma posición
            setSeen([id], !video.seen);
        } else if (key === 'p') {
            event.preventDefault();
            playAll();
        }
    });

    // --- Buscar videos nuevos ----------------------------------------------

    async function refreshFavorites() {
        pendingSeen = new Map();
        setUpdateStatus('Buscando videos nuevos en YouTube…', 'is-loading');
        try {
            const response = await fetch('/api/favoritos/actualizar', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: '{}'
            });
            const result = await response.json();
            const before = new Set(videos.map(video => video.video_id));
            videos = (result.videos || []).map(video => (
                pendingSeen.has(video.video_id) ? { ...video, seen: pendingSeen.get(video.video_id) } : video
            ));
            const added = videos.filter(video => !before.has(video.video_id)).length;
            render();
            if (!result.success) {
                setUpdateStatus(result.message || 'No se pudo consultar YouTube. Se muestran los videos guardados.', 'is-error');
            } else if (added) {
                setUpdateStatus(`${added} video${added === 1 ? '' : 's'} nuevo${added === 1 ? '' : 's'}.`, 'is-success');
                setTimeout(() => setUpdateStatus(''), 5000);
            } else {
                setUpdateStatus('');
            }
        } catch (error) {
            console.error('No se pudieron buscar videos nuevos', error);
            setUpdateStatus('No se pudo consultar YouTube. Se muestran los videos guardados.', 'is-error');
        } finally {
            pendingSeen = null;
        }
    }

    // --- Por tag -------------------------------------------------------------

    function setupTagPicker() {
        const picker = $('tag-picker');
        const daysPicker = $('days-picker');
        const info = $('tag-picker-info');
        if (!picker) return;

        const params = new URLSearchParams(location.search);
        let days = Number(params.get('dias')) || Number(daysPicker?.querySelector('.active')?.dataset.days) || 7;
        let requestId = 0;
        let timer = null;

        const selectedTags = () => Array.from(picker.querySelectorAll('.tag-filter.selected')).map(b => b.dataset.tag);

        async function load() {
            const tags = selectedTags();
            const query = new URLSearchParams();
            if (tags.length) query.set('tags', tags.join(','));
            query.set('dias', String(days));
            history.replaceState(null, '', `?${query}`);
            picker.classList.toggle('filtering', tags.length > 0);

            const myRequest = ++requestId;
            if (!tags.length) {
                videos = [];
                info.textContent = '';
                setUpdateStatus('');
                render();
                return;
            }
            setUpdateStatus('Buscando videos en YouTube…', 'is-loading');
            try {
                const response = await fetch(`/api/videos?${query}`);
                const result = await response.json();
                if (myRequest !== requestId) return;  // ya se pidió otra combinación
                videos = result.videos || [];
                info.textContent = result.cached
                    ? `${result.channel_count} canales · consultado hace un rato, sin gastar cuota`
                    : `${result.channel_count} canales · ≈${result.channel_count} unidades de cuota`;
                render();
                setUpdateStatus(result.success ? '' : (result.message || 'No se pudo consultar YouTube.'), result.success ? '' : 'is-error');
            } catch (error) {
                if (myRequest !== requestId) return;
                console.error('No se pudieron buscar los videos', error);
                setUpdateStatus('No se pudo consultar YouTube.', 'is-error');
            }
        }

        // Una pausa corta: elegir varios tags seguidos hace una sola consulta
        const scheduleLoad = () => { clearTimeout(timer); timer = setTimeout(load, 700); };

        picker.addEventListener('click', (event) => {
            const button = event.target.closest('.tag-filter');
            if (!button) return;
            button.classList.toggle('selected');
            scheduleLoad();
        });
        daysPicker?.addEventListener('click', (event) => {
            const button = event.target.closest('.segmented-option');
            if (!button) return;
            days = Number(button.dataset.days);
            daysPicker.querySelectorAll('.segmented-option').forEach(b => b.classList.toggle('active', b === button));
            scheduleLoad();
        });

        load();
    }

    render();
    if (isFavorites) refreshFavorites();
    if (mode === 'tags') setupTagPicker();
})();
