// plays a list of steps with the keys and the view a player has, one move per server tick
// setang only turns the view, never faster than TURN, because the turn keys go by the clock on the wall
const TURN = 10.0;
const DEGREES = 57.29577951308232;

::pilot <- { steps = [], number = 0, step = null, tick = 0, began = 0, held = {}, pitch = 0.0, yaw = 0.0, last = null,
	seen = {} };

::Player <- function() { return Entities.FindByClassname(null, "player") }
::Find <- function(name)
{
	local found = Entities.FindByName(null, name);
	return found ? found : Entities.FindByClassname(null, name);
}
::Nearest <- function(classname)
{
	return Entities.FindByClassnameNearest(classname, Player().GetOrigin(), 4096);
}
::At <- function(o) { return format("%.2f %.2f %.2f", o.x, o.y, o.z) }
::Hold <- function(key)
{
	if (!(key in pilot.held))
	{
		pilot.held[key] <- true;
		SendToConsole("+" + key);
	}
}
::Release <- function(key)
{
	if (key in pilot.held)
	{
		delete pilot.held[key];
		SendToConsole("-" + key);
	}
}
::Wrap <- function(angle)
{
	while (angle > 180) angle -= 360;
	while (angle < -180) angle += 360;
	return angle;
}
::Limit <- function(value, most) { return value > most ? most : value < -most ? -most : value }

// how many degrees are left to turn
::Turn <- function(pitch, yaw)
{
	local up = Wrap(pitch - pilot.pitch);
	local round = Wrap(yaw - pilot.yaw);
	pilot.pitch += Limit(up, TURN);
	pilot.yaw = Wrap(pilot.yaw + Limit(round, TURN));
	SendToConsole(format("setang %.4f %.4f 0", pilot.pitch, pilot.yaw));
	return fabs(up) + fabs(round);
}
::TurnTo <- function(target)
{
	local d = target - Player().EyePosition();
	return Turn(-atan2(d.z, sqrt(d.x * d.x + d.y * d.y)) * DEGREES, atan2(d.y, d.x) * DEGREES);
}
// counts how often an output of the map's own entity has fired since the first time this was asked
::Fired <- function(entity, output)
{
	local key = entity.entindex() + output;
	if (!(key in pilot.seen))
	{
		pilot.seen[key] <- 0;
		entity.ValidateScriptScope();
		entity.GetScriptScope()["Pilot" + output] <- function() : (key) { ::pilot.seen[key]++ };
		entity.ConnectOutput(output, "Pilot" + output);
	}
	return pilot.seen[key];
}

// every step below returns a function that is called once per tick until it returns true

// he slides about 28 units after the key goes up
::Walk <- function(x, y, near = 28.0, pitch = 0.0)
{
	local my = { still = 0 };
	return function() : (x, y, near, pitch, my)
	{
		local o = Player().GetOrigin();
		local dx = x - o.x;
		local dy = y - o.y;
		if (sqrt(dx * dx + dy * dy) < near)
		{
			Release("forward");
			return true;
		}
		local left = Turn(pitch, atan2(dy, dx) * DEGREES);
		if (left < 30) Hold("forward"); else if (left > 60) Release("forward");
		my.still = "forward" in pilot.held && (o - pilot.last).Length() < 0.2 ? my.still + 1 : 0;
		if (my.still > 90) throw "he walks but does not move";
	}
}
// walks up to something until he can reach it
::Approach <- function(entity)
{
	local o = entity.GetOrigin();
	return Walk(o.x, o.y, 88.0);
}
// walks towards a portal until he comes out of the other one
::Enter <- function(x, y)
{
	local walk = Walk(x, y, 0.0);
	return function() : (walk)
	{
		if ((Player().GetOrigin() - pilot.last).Length() < 40) return walk() && false;
		Release("forward");
		return true;
	}
}
::Look <- function(x, y, z)
{
	return function() : (x, y, z) { return TurnTo(Vector(x, y, z)) < 0.01 }
}
::Wait <- function(seconds)
{
	local end = Time() + seconds;
	return function() : (end) { return Time() >= end }
}
::Until <- function(expression)
{
	return compilestring("return " + expression);
}
::Shoot <- function(key, x, y, z)
{
	local target = Vector(x, y, z);
	local my = { ticks = 0 };
	return function() : (key, target, my)
	{
		if (!my.ticks && TurnTo(target) > 0.01) return;
		my.ticks++;
		if (my.ticks == 6) Hold(key);
		if (my.ticks == 9) Release(key);
		if (my.ticks < 40) return;
		for (local portal = null; portal = Entities.FindByClassname(portal, "prop_portal"); )
			if ((portal.GetOrigin() - target).Length() < 48) return true;
		throw "no portal opened there";
	}
}
::Blue <- function(x, y, z) { return Shoot("attack", x, y, z) }
::Orange <- function(x, y, z) { return Shoot("attack2", x, y, z) }
// looks at an entity and presses use until the output says that it worked
::Use <- function(entity, output)
{
	local before = Fired(entity, output);
	local my = { ticks = 0 };
	return function() : (entity, output, before, my)
	{
		if (Fired(entity, output) > before)
		{
			Release("use");
			return true;
		}
		if (TurnTo(entity.GetCenter()) > 1) return;
		my.ticks++;
		if (my.ticks == 10) Hold("use");
		if (my.ticks == 13) Release("use");
		if (my.ticks == 60) throw "use did nothing";
	}
}
::Grab <- function(entity) { return Use(entity, "OnPlayerPickup") }
// keeps looking at something while one of them moves, and takes it when it comes within reach
::Catch <- function(entity)
{
	local before = Fired(entity, "OnPlayerPickup");
	return function() : (entity, before)
	{
		TurnTo(entity.GetCenter());
		// a press counts once, so the key goes up again after each try
		if ("use" in pilot.held) Release("use");
		else if ((entity.GetCenter() - Player().EyePosition()).Length() < 100) Hold("use");
		if (Fired(entity, "OnPlayerPickup") == before) return;
		Release("use");
		return true;
	}
}
::Drop <- function(entity)
{
	local before = Fired(entity, "OnPhysGunDrop");
	local my = { ticks = 0 };
	return function() : (entity, before, my)
	{
		my.ticks++;
		if (my.ticks == 1) Hold("use");
		if (my.ticks == 4) Release("use");
		if (my.ticks > 4 && Fired(entity, "OnPhysGunDrop") > before) return true;
		if (my.ticks == 60) throw "he did not let go";
	}
}
::Jump <- function()
{
	local my = { ticks = 0 };
	return function() : (my)
	{
		my.ticks++;
		if (my.ticks == 1) Hold("jump");
		if (my.ticks == 4) Release("jump");
		return my.ticks == 5;
	}
}

// the level change ends this script, so this step never does
::Leave <- function(level)
{
	printl("PILOT LEAVE for " + level);
	return function() { return false }
}

::PilotFail <- function(why)
{
	foreach (key, _ in clone pilot.held) Release(key);
	printl(format("PILOT FAIL step %d %s: %s, after %.1f s, player at %s, looking %.1f %.1f", pilot.number,
		pilot.steps[pilot.number][0], why, Time() - pilot.began, At(Player().GetOrigin()), pilot.pitch, pilot.yaw));
}
::PilotTick <- function()
{
	local player = Player();
	local o = player.GetOrigin();
	pilot.tick++;
	if (player.GetHealth() <= 0) return PilotFail("he died");
	// a portal turns him
	if (pilot.last && (o - pilot.last).Length() > 40) pilot.yaw = player.GetAngles().y;
	try
	{
		while (true)
		{
			if (!pilot.step)
			{
				if (pilot.number == pilot.steps.len())
				{
					printl(format("PILOT DONE tick %d at %s", pilot.tick, At(o)));
					return;
				}
				pilot.step = compilestring("return " + pilot.steps[pilot.number][0])();
				pilot.began = Time();
			}
			if (!pilot.step()) break;
			printl(format("PILOT STEP %d tick %d at %s", pilot.number, pilot.tick, At(o)));
			pilot.step = null;
			pilot.number++;
		}
		if (Time() - pilot.began > pilot.steps[pilot.number][1]) throw "it takes too long";
	}
	catch (why)
	{
		return PilotFail(why);
	}
	pilot.last = o;
	// an event with this delay arrives in the next tick
	EntFireByHandle(player, "RunScriptCode", "PilotTick()", 0.001, null, null);
}
::PilotStart <- function(steps)
{
	pilot.steps = steps;
	// the level runs before anyone can start this, so it waits for a tick that every play has
	if (Time() > 8.1) return printl("PILOT FAIL the level ran for " + Time() + " s before he could start");
	if (Time() < 8) return EntFireByHandle(Player(), "RunScriptCode", "PilotStart(pilot.steps)", 0.001, null, null);
	pilot.number = 0;
	pilot.step = null;
	pilot.last = Player().GetOrigin();
	pilot.yaw = Player().GetAngles().y;
	PilotTick();
}
