"use strict";

const $ = id => document.getElementById(id);

let dashboard = {
    tasks: [],
    contributors: [],
    expertise: [],
    priorities: []
};

async function api(path, data) {
    const options = data === undefined ? {} : {
        method: "POST",
        headers: {
            "Content-Type": "application/json"
        },
        body: JSON.stringify(data)
    };

    const response = await fetch(path, options);
    const result = await response.json();

    if (!response.ok || result.error) {
        throw new Error(result.error || "Request failed");
    }

    return result;
}

function notify(message) {
    const element = $("notification");
    element.textContent = message;
    element.hidden = false;

    setTimeout(() => {
        element.hidden = true;
    }, 5000);
}

function label(value) {
    return String(value || "")
        .replace(/_/g, " ")
        .replace(/\b\w/g, c => c.toUpperCase());
}

function age(timestamp) {
    const seconds = Math.max(
        0,
        Math.floor(Date.now() / 1000 - timestamp)
    );

    if (seconds < 60) return seconds + "s";
    if (seconds < 3600) {
        return Math.floor(seconds / 60) + "m";
    }
    if (seconds < 86400) {
        return Math.floor(seconds / 3600) + "h";
    }

    return Math.floor(seconds / 86400) + "d";
}

function button(text, action) {
    const element = document.createElement("button");
    element.type = "button";
    element.className = "secondary";
    element.textContent = text;

    element.addEventListener("click", async () => {
        try {
            await action();
        } catch (error) {
            notify(error.message);
        }
    });

    return element;
}

function fillSelect(element, values) {
    const previous = element.value;
    element.replaceChildren();

    values.forEach(item => {
        const option = document.createElement("option");

        option.value = typeof item === "object"
            ? item.id : item;

        option.textContent = typeof item === "object"
            ? item.name : item;

        element.appendChild(option);
    });

    if ([...element.options].some(
        option => option.value === previous
    )) {
        element.value = previous;
    }
}

function renderStats() {
    const tasks = dashboard.tasks;

    $("total-count").textContent = tasks.length;

    $("routing-count").textContent = tasks.filter(
        t => /routing|pending/.test(t.status)
    ).length;

    $("accepted-count").textContent = tasks.filter(
        t => t.status === "accepted"
    ).length;

    $("attention-count").textContent = tasks.filter(
        t => /attention|failed|unresolved|no_match|declined|timeout/.test(t.status)
    ).length;
}

function renderTasks() {
    const search = $("search-input").value.toLowerCase();
    const status = $("status-filter").value;
    const priority = $("priority-filter").value;

    const tasks = dashboard.tasks.filter(task => {
        const matchesSearch = [
            task.title,
            task.description,
            task.expertise,
            task.contributor_name
        ].join(" ").toLowerCase().includes(search);

        const matchesStatus =
            !status || status === "all" ||
            task.status === status;

        const matchesPriority =
            !priority || priority === "all" ||
            task.priority.toLowerCase() ===
            priority.toLowerCase();

        return matchesSearch &&
            matchesStatus && matchesPriority;
    });

    const table = $("task-table");
    table.replaceChildren();

    tasks.forEach(task => {
        const row = document.createElement("tr");

        [
            task.title,
            task.expertise,
            task.priority,
            age(task.created_at),
            label(task.status),
            task.contributor_name || "Unassigned"
        ].forEach(value => {
            const cell = document.createElement("td");
            cell.textContent = value;
            row.appendChild(cell);
        });

        const actions = document.createElement("td");

        if (task.status !== "accepted") {
            actions.appendChild(button(
                "Route",
                () => openRouting(task)
            ));

            actions.appendChild(button(
                "Assign",
                () => openAssignment(task)
            ));
        }

        if (/routing|pending/.test(task.status)) {
            actions.appendChild(button(
                "Cancel",
                () => taskAction(task.id, "cancel", {})
            ));
        }

        if (task.assignment_id &&
            /offered/.test(task.status)) {

            actions.appendChild(button(
                "Accept",
                () => taskAction(task.id, "respond", {
                    assignment_id: task.assignment_id,
                    outcome: "accepted"
                })
            ));

            actions.appendChild(button(
                "Decline",
                () => taskAction(task.id, "respond", {
                    assignment_id: task.assignment_id,
                    outcome: "declined"
                })
            ));
        }

        actions.appendChild(button(
            "History",
            () => openHistory(task)
        ));

        row.appendChild(actions);
        table.appendChild(row);
    });

    if (!tasks.length) {
        const row = document.createElement("tr");
        const cell = document.createElement("td");
        cell.colSpan = 7;
        cell.textContent = "No matching tasks.";
        row.appendChild(cell);
        table.appendChild(row);
    }

    $("table-footer").textContent =
        "Showing " + tasks.length +
        " of " + dashboard.tasks.length + " tasks";
}

function renderContributors() {
    const container = $("contributor-list");
    container.replaceChildren();

    dashboard.contributors.forEach(person => {
        const card = document.createElement("div");
        card.className = "contributor-card";

        const name = document.createElement("strong");
        name.textContent = person.name;

        const expertise = document.createElement("p");
        expertise.textContent =
            (person.expertise || []).join(", ");

        card.append(name, expertise);
        container.appendChild(card);
    });
}

async function refresh() {
    try {
        dashboard = await api("/api/dashboard");

        $("connection-status").textContent = "Connected";

        renderStats();
        renderTasks();
        renderContributors();

        fillSelect(
            $("task-expertise"),
            dashboard.expertise
        );

        fillSelect(
            $("task-priority"),
            dashboard.priorities
        );

    } catch (error) {
        $("connection-status").textContent =
            "Disconnected";

        console.error(error);
    }
}

async function taskAction(id, action, data) {
    await api(
        "/api/tasks/" + id + "/" + action,
        data
    );

    notify("Task updated successfully.");
    await refresh();
}

function openRouting(task) {
    $("routing-task-id").value = task.id;
    $("routing-task-name").textContent = task.title;
    $("routing-scenario").value = "random";
    $("routing-dialog").showModal();
}

function openAssignment(task) {
    $("assign-task-id").value = task.id;
    $("assign-task-name").textContent = task.title;

    const eligible = dashboard.contributors.filter(
        person => person.expertise.includes(task.expertise)
    );

    fillSelect(
        $("assign-contributor"),
        eligible
    );

    $("assign-dialog").showModal();
}

async function openHistory(task) {
    const history = await api(
        "/api/tasks/" + task.id + "/history"
    );

    const container = $("history-content");
    container.replaceChildren();

    const heading = document.createElement("h3");
    heading.textContent = task.title;

    const content = document.createElement("pre");
    content.style.whiteSpace = "pre-wrap";
    content.textContent = JSON.stringify(history, null, 2);

    container.append(heading, content);

    $("history-dialog").showModal();
}

function bindForm(id, handler) {
    $(id).addEventListener("submit", async event => {
        event.preventDefault();

        try {
            await handler();
        } catch (error) {
            notify(error.message);
        }
    });
}

function initialize() {
    $("create-task-btn").addEventListener("click", () => {
        $("create-form").reset();
        $("create-dialog").showModal();
    });

    $("refresh-btn").addEventListener("click", refresh);

    $("search-input").addEventListener("input", renderTasks);
    $("status-filter").addEventListener("change", renderTasks);
    $("priority-filter").addEventListener("change", renderTasks);

    document.querySelectorAll("[data-close]").forEach(
        element => {
            element.addEventListener("click", () => {
                $(element.dataset.close).close();
            });
        }
    );

    bindForm("create-form", async () => {
        await api("/api/tasks", {
            title: $("task-title").value.trim(),
            description: $("task-description").value.trim(),
            expertise: $("task-expertise").value,
            priority: $("task-priority").value
        });

        $("create-dialog").close();
        notify("Task created successfully.");
        await refresh();
    });

    bindForm("routing-form", async () => {
        await taskAction(
            $("routing-task-id").value,
            "route",
            {
                scenario: $("routing-scenario").value
            }
        );

        $("routing-dialog").close();
    });

    bindForm("assign-form", async () => {
        await taskAction(
            $("assign-task-id").value,
            "assign",
            {
                contributor_id: Number(
                    $("assign-contributor").value
                )
            }
        );

        $("assign-dialog").close();
    });

    refresh();
    setInterval(refresh, 3000);
}

if (document.readyState === "loading") {
    document.addEventListener(
        "DOMContentLoaded",
        initialize
    );
} else {
    initialize();
}
