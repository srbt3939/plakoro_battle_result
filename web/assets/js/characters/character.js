const requestedCharacterId = new URLSearchParams(window.location.search).get("id");
const characterId = /^\d+$/.test(requestedCharacterId || "") ? Number(requestedCharacterId) : null;
let characterName = "";
const ASSET_PATH = "../";

function getIdentityHTML(name, pokemonId, className = "") {
    return getPokemonIdentityHTML(name, pokemonId, {
        assetPrefix: ASSET_PATH,
        asLink: false,
        className,
    });
}

function getTypeHTML(types) {
    return getTypeImagesHTML(types, { assetPrefix: ASSET_PATH, wrapItem: true });
}

function getPokemonDisplayHTML(pokemon) {
    const typeHTML = getTypeHTML([pokemon.type1, pokemon.type2]);
    const weaknessHTML = getTypeHTML(pokemon.weaknesses || []);
    return `${getIdentityHTML(pokemon.name, pokemon.id)}`
        + `${typeHTML ? `<span class="pokemon-meta">${typeHTML}</span>` : ""}`
        + `${weaknessHTML ? `<span class="pokemon-meta"><span class="pokemon-meta-label">弱点：</span>${weaknessHTML}</span>` : ""}`;
}

function setCharacterNames() {
    document.querySelectorAll("span[data-character-name]").forEach(el => {
        el.textContent = characterName;
    });
    document.title = `${characterName} 対戦データ | ON PLA!`;
}

function renderSummary(summary, usageCount) {
    const wins = summary.wins;
    const battles = summary.battles;
    const topOpponent = summary.top_opponent;

    document.getElementById("character-win-rate").textContent = `${formatRate(wins, battles)}%`;
    document.getElementById("character-record").textContent = `${wins}勝 ${battles - wins}敗`;
    document.getElementById("character-battles").textContent = `${usageCount}試合`;
    document.getElementById("character-top-opponent").innerHTML =
        topOpponent ? getIdentityHTML(topOpponent.name, topOpponent.id) : "-";
    document.getElementById("character-top-opponent-note").textContent =
        topOpponent ? `${topOpponent.battles}戦` : "-";
    document.getElementById("character-identity").innerHTML =
        getIdentityHTML(characterName, characterId, "detail-pokemon-name");
}

function renderPlayerRanking(playerUsage) {
    const ranking = [...playerUsage]
        .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, "ja"))
        .slice(0, 3);
    document.getElementById("character-player-ranking").innerHTML = ranking.length
        ? ranking.map((player, index) =>
            `<a class="character-player-card" href="../players/player.html?id=${encodeURIComponent(player.id)}"><span class="character-player-rank">${index + 1}位</span><span class="character-player-name">${escapeHTML(player.name)}</span><span class="character-player-usage">${player.count}試合</span></a>`
        ).join("")
        : "<p>プレイヤー別の使用データがありません。</p>";
}

function renderMatchups(matchups) {
    document.getElementById("character-matchups").innerHTML = matchups.length ? matchups.map(matchup => {
        const characterIsFirst = matchup.pokemon1.id === characterId;
        const pokemon1 = characterIsFirst ? matchup.pokemon1 : matchup.pokemon2;
        const pokemon2 = characterIsFirst ? matchup.pokemon2 : matchup.pokemon1;
        const pokemon1WinRate = characterIsFirst ? matchup.pokemon1_win_rate : matchup.pokemon2_win_rate;
        const pokemon2WinRate = characterIsFirst ? matchup.pokemon2_win_rate : matchup.pokemon1_win_rate;
        const pokemon1IsLower = pokemon1WinRate < pokemon2WinRate;
        const pokemon2IsLower = pokemon2WinRate < pokemon1WinRate;
        return `
            <div class="matchup-row">
                <span class="matchup-pokemon">
                    <span class="pokemon-name-bold">${getPokemonDisplayHTML(pokemon1)}</span><br>
                    <span class="pokemon-rate">${formatPercentage(pokemon1WinRate)}%</span>
                </span>
                <span class="vs">VS<br>${matchup.battles}戦</span>
                <span class="matchup-pokemon">
                    <span class="pokemon-name-bold">${getPokemonDisplayHTML(pokemon2)}</span><br>
                    <span class="pokemon-rate">${formatPercentage(pokemon2WinRate)}%</span>
                </span>
                <div class="matchup-meter" role="img" aria-label="${escapeHTML(pokemon1.name)} ${formatPercentage(pokemon1WinRate)}%、${escapeHTML(pokemon2.name)} ${formatPercentage(pokemon2WinRate)}%">
                    <span class="matchup-meter-pokemon1${pokemon1IsLower ? " is-lower" : ""}" style="width: ${pokemon1WinRate}%"></span>
                    <span class="matchup-meter-pokemon2${pokemon2IsLower ? " is-lower" : ""}" style="width: ${pokemon2WinRate}%"></span>
                </div>
            </div>`;
    }).join("") : "<p>対戦データがありません。</p>";
}

function renderRecentBattles(recentBattles) {
    document.getElementById("character-recent-battles").innerHTML = recentBattles.length ? recentBattles.map(battle => {
        const isP1 = battle.player1.pokemon_id === characterId || battle.player1.end_pokemon_id === characterId;
        const player = isP1 ? battle.player1 : battle.player2;
        const opponent = isP1 ? battle.player2 : battle.player1;
        const orderLabel = formatTurnOrder(battle.first_player, isP1);
        const result = player.result === "win" ? "WIN" : "LOSE";
        const resultClass = player.result === "win" ? "is-win" : "is-lose";
        const oppName = opponent.end_pokemon || opponent.pokemon;
        const oppId = opponent.end_pokemon_id || opponent.pokemon_id;
        return `<div class="character-recent-row"><span class="recent-battle-number">第${battle.id}戦</span><span class="recent-result ${resultClass}">${result}</span>${getIdentityHTML(oppName, oppId)}<span class="recent-opponent-type">${getTypeHTML([opponent.type1, opponent.type2])}</span><span class="recent-order">${orderLabel}</span></div>`;
    }).join("") : "<p>試合データがありません。</p>";
}

function renderEvolutionTransitions(transition) {
    const container = document.getElementById("character-evolution-transitions");
    if (!container) return;

    if (!transition || !transition.end_forms?.length) {
        container.innerHTML = "<p>対戦データがありません。</p>";
        return;
    }

    container.innerHTML = `
        <div class="evolution-form-list">
            ${transition.end_forms.map(f => `
                <div class="evolution-form-row">
                    <span class="evolution-form-name">
                        ${getIdentityHTML(f.end_pokemon_name, f.end_pokemon_id)}
                        ${f.end_pokemon_id === transition.start_pokemon_id ? '<span class="evolution-badge">進化なし</span>' : ""}
                    </span>
                    <div class="evolution-bar-track">
                        <div class="evolution-bar-fill" style="width: ${f.rate}%"></div>
                    </div>
                    <span class="evolution-form-meta">${f.battles}戦 (${Number(f.rate).toFixed(1)}%) / ${f.wins}勝${f.losses}敗 (勝率 ${Number(f.win_rate).toFixed(1)}%)</span>
                </div>
            `).join("")}
        </div>
    `;
}

async function renderSeason(season) {
    const mainEl = document.querySelector("main");
    try {
        const data = await apiFetch(
            `/api/characters/${encodeURIComponent(characterId)}?scope=${encodeURIComponent(season)}`
        );
        characterName = data.pokemon.name;
        setCharacterNames();
        renderSummary(data.summary, data.usage_count);
        document.getElementById("character-order-stats").innerHTML = renderOrderStatsHTML(data.order);
        renderEvolutionTransitions(data.evolution_transition);
        renderPlayerRanking(data.player_usage);
        renderMatchups(data.matchups);
        renderRecentBattles(data.recent_battles);
    } catch (error) {
        renderApiError(mainEl, error, () => renderSeason(season));
    }
}

async function main() {
    if (!Number.isSafeInteger(characterId)) {
        document.querySelector("main").innerHTML = '<p class="load-error">キャラクターIDが指定されていません。</p>';
        return;
    }
    await Promise.all([loadEmojiData(ASSET_PATH), initMemberBar(ASSET_PATH)]);
    const seasonSelect = document.getElementById("season-select");
    await renderSeason(seasonSelect.value);
    seasonSelect.addEventListener("change", () => renderSeason(seasonSelect.value));
}

main();
