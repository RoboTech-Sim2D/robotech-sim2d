// -*-c++-*-

/*
 *Copyright:

 Copyright (C) Hidehisa AKIYAMA

 This code is free software; you can redistribute it and/or modify
 it under the terms of the GNU General Public License as published by
 the Free Software Foundation; either version 3, or (at your option)
 any later version.

 This code is distributed in the hope that it will be useful,
 but WITHOUT ANY WARRANTY; without even the implied warranty of
 MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 GNU General Public License for more details.

 You should have received a copy of the GNU General Public License
 along with this code; see the file COPYING.  If not, write to
 the Free Software Foundation, 675 Mass Ave, Cambridge, MA 02139, USA.

 *EndCopyright:
 */

/////////////////////////////////////////////////////////////////////

#ifdef HAVE_CONFIG_H
#include <config.h>
#endif

#include "bhv_set_play_kick_in.h"

#include "strategy.h"

#include "bhv_set_play.h"
#include "bhv_go_to_placed_ball.h"
#include "bhv_planned_action.h"

#include "intention_wait_after_set_play_kick.h"

#include "basic_actions/basic_actions.h"
#include "basic_actions/body_go_to_point.h"
#include "basic_actions/body_kick_one_step.h"
#include "basic_actions/body_advance_ball.h"
#include "basic_actions/body_pass.h"
#include "basic_actions/neck_scan_field.h"
#include "basic_actions/neck_turn_to_ball_or_scan.h"

#include <rcsc/player/player_agent.h>
#include <rcsc/player/debug_client.h>
#include <rcsc/player/say_message_builder.h>

#include <rcsc/common/logger.h>
#include <rcsc/common/server_param.h>

#include <rcsc/math_util.h>
#include <rcsc/geom/segment_2d.h>

#include <algorithm>
#include <limits>

using namespace rcsc;

// ===================================================================
// P06: CORNER ENSAYADO (jugada nueva, 2026-11)
//  Slots (side = lado del balon):
//   0 punto penal (rematador)   1 segundo palo   2 primer palo
//   3 borde del area (llegador) 4 opcion corta junto al banderin
//  - Los no-pateadores 7..11 se asignan a slots por cercania de su home
//    (Strategy) en orden de prioridad -> todos calculan lo mismo.
//  - El pateador evalua cada slot (companero cerca, rival lejos, linea
//    de pase limpia) y alterna preferencia centro/corto entre corners
//    para no ser predecible. Si nada es viable -> flujo original.
// ===================================================================
namespace {

const bool kUseCornerPlay = true;  // apagar aqui si la tanda no pasa el gate
const int kCornerSlots = 5;

bool
is_our_corner( const WorldModel & wm )
{
    return wm.gameMode().type() == GameMode::CornerKick_
        && wm.gameMode().side() == wm.ourSide();
}

void
corner_slots( const WorldModel & wm,
              Vector2D * slots )
{
    const ServerParam & SP = ServerParam::i();
    const double L = SP.pitchHalfLength();
    const double side = ( wm.ball().pos().y >= 0.0 ? 1.0 : -1.0 );
    slots[0].assign( L - 11.0, side * 1.0 );
    slots[1].assign( L - 5.5, -side * 6.0 );
    slots[2].assign( L - 5.5, side * 5.0 );
    slots[3].assign( L - 17.0, -side * 2.0 );
    slots[4].assign( L - 9.0, side * ( SP.pitchHalfWidth() - 6.0 ) );
}

int
corner_kicker_unum( const WorldModel & wm )
{
    int best = 0;
    double best_d2 = std::numeric_limits< double >::max();
    for ( int unum = 1; unum <= 11; ++unum )
    {
        if ( unum == wm.ourGoalieUnum() ) continue;
        const Vector2D h = Strategy::i().getPosition( unum );
        if ( ! h.isValid() ) continue;
        const double d2 = h.dist2( wm.ball().pos() );
        if ( d2 < best_d2 ) { best_d2 = d2; best = unum; }
    }
    return best;
}

// slot asignado a 'unum' o -1
int
corner_slot_of( const WorldModel & wm,
                const int unum )
{
    Vector2D slots[kCornerSlots];
    corner_slots( wm, slots );
    const int kicker = corner_kicker_unum( wm );

    bool used[12] = { false };
    for ( int s = 0; s < kCornerSlots; ++s )
    {
        int best = -1;
        double best_d2 = std::numeric_limits< double >::max();
        for ( int u = 7; u <= 11; ++u )
        {
            if ( u == kicker || used[u] || u == wm.ourGoalieUnum() ) continue;
            const Vector2D h = Strategy::i().getPosition( u );
            if ( ! h.isValid() ) continue;
            const double d2 = h.dist2( slots[s] );
            if ( d2 < best_d2 ) { best_d2 = d2; best = u; }
        }
        if ( best < 0 ) continue;
        used[best] = true;
        if ( best == unum ) return s;
    }
    return -1;
}

bool
do_corner_play( PlayerAgent * agent )
{
    const WorldModel & wm = agent->world();
    const ServerParam & SP = ServerParam::i();

    // alternancia por corner (no por ciclo)
    static GameTime s_last_start( -1, 0 );
    static int s_corner_n = 0;
    if ( wm.lastSetPlayStartTime() != s_last_start )
    {
        s_last_start = wm.lastSetPlayStartTime();
        ++s_corner_n;
    }
    const bool prefer_short = ( s_corner_n % 2 == 0 );

    Vector2D slots[kCornerSlots];
    corner_slots( wm, slots );

    const double max_ball_speed = wm.self().kickRate() * SP.maxPower();
    const AbstractPlayerObject * their_goalie = wm.getTheirGoalie();

    double best_score = -std::numeric_limits< double >::max();
    Vector2D best_target = Vector2D::INVALIDATED;
    double best_speed = 0.0;
    int best_slot = -1;

    for ( int s = 0; s < kCornerSlots; ++s )
    {
        // receptor: companero mas cercano al slot
        const PlayerObject * recv = nullptr;
        double recv_d = 1000.0;
        for ( const PlayerObject * tm : wm.teammates() )
        {
            if ( ! tm || tm->goalie() || tm->posCount() > 5 ) continue;
            const double d = tm->pos().dist( slots[s] );
            if ( d < recv_d ) { recv_d = d; recv = tm; }
        }
        if ( ! recv || recv_d > 3.5 ) continue;

        Vector2D target = recv->inertiaFinalPoint();
        if ( s != 4 ) target.x += 0.5;  // un poco hacia porteria
        const double dist = wm.ball().pos().dist( target );
        if ( dist < 3.0 ) continue;

        // centros: el portero rival no debe llegar antes
        if ( s <= 2 && their_goalie
             && their_goalie->pos().dist( target ) < recv_d + 3.0 )
        {
            continue;
        }

        // rival mas cercano al punto y rivales sobre la linea de pase
        double opp_d = 1000.0;
        int blockers = 0;
        const Segment2D line( wm.ball().pos(), target );
        for ( const PlayerObject * op : wm.opponents() )
        {
            if ( ! op || op->posCount() > 10 ) continue;
            opp_d = std::min( opp_d, op->pos().dist( target ) );
            const Vector2D proj = line.projection( op->pos() );
            if ( ! proj.isValid() ) continue;
            const double along = wm.ball().pos().dist( proj );
            if ( op->pos().dist( proj ) < 1.0 + along * 0.07 )
            {
                ++blockers;
            }
        }
        if ( opp_d < recv_d + 0.8 ) continue;
        if ( blockers > 0 ) continue;

        const double end_speed = ( s == 4 ? 1.2 : 1.5 );
        double speed = calc_first_term_geom_series_last( end_speed, dist, SP.ballDecay() );
        if ( speed > max_ball_speed * 1.05 && s != 0 ) continue;  // no llega con fuerza
        speed = std::min( speed, max_ball_speed );

        double score = opp_d - recv_d;
        if ( s == 0 ) score += 1.5;              // remate frontal
        if ( s == 4 && prefer_short ) score += 2.0;
        if ( s != 4 && ! prefer_short ) score += 1.0;

        if ( score > best_score )
        {
            best_score = score;
            best_target = target;
            best_speed = speed;
            best_slot = s;
        }
    }

    if ( best_slot < 0 )
    {
        return false;
    }

    agent->debugClient().addMessage( "Corner:Slot%d", best_slot );
    agent->debugClient().setTarget( best_target );
    dlog.addText( Logger::TEAM,
                  __FILE__": (corner play) slot=%d target=(%.1f %.1f) speed=%.2f",
                  best_slot, best_target.x, best_target.y, best_speed );

    Body_KickOneStep( best_target, best_speed ).execute( agent );
    agent->setNeckAction( new Neck_ScanField() );
    agent->setIntention( new IntentionWaitAfterSetPlayKick() );
    return true;
}

} // end noname namespace

/*-------------------------------------------------------------------*/
/*!
  execute action
*/
bool
Bhv_SetPlayKickIn::execute( PlayerAgent * agent )
{
    dlog.addText( Logger::TEAM,
                  __FILE__": Bhv_SetPlayKickIn" );

    if ( Bhv_SetPlay::is_kicker( agent ) )
    {
        doKick( agent );
    }
    else
    {
        doMove( agent );
    }

    return true;
}

/*-------------------------------------------------------------------*/
/*!

 */
void
Bhv_SetPlayKickIn::doKick( PlayerAgent * agent )
{
    const WorldModel & wm = agent->world();

    //
    // go to the kick position
    //
    AngleDeg ball_place_angle = ( wm.ball().pos().y > 0.0
                                  ? -90.0
                                  : 90.0 );
    if ( Bhv_GoToPlacedBall( ball_place_angle ).execute( agent ) )
    {
        return;
    }

    //
    // wait
    //

    if ( doKickWait( agent ) )
    {
        return;
    }

    //
    // kick
    //

    const double max_ball_speed = wm.self().kickRate() * ServerParam::i().maxPower();

    //
    // P06: corner ensayado
    //
    if ( kUseCornerPlay
         && is_our_corner( wm )
         && do_corner_play( agent ) )
    {
        return;
    }

    //
    // pass
    //
    if ( Bhv_PlannedAction().execute( agent ) )
    {
        agent->setIntention( new IntentionWaitAfterSetPlayKick() );
        agent->debugClient().addMessage( "KickIn:Plan" );
        return;
    }
    // {
    //     Vector2D target_point;
    //     double ball_speed = 0.0;
    //     if  ( Body_Pass::get_best_pass( wm,
    //                                     &target_point,
    //                                     &ball_speed,
    //                                     NULL )
    //           && target_point.x > -35.0
    //           && target_point.x < 50.0 )
    //     {
    //         agent->debugClient().addMessage( "KickIn:Pass" );
    //         // enforce one step kick
    //         ball_speed = std::min( ball_speed, max_ball_speed );
    //         dlog.addText( Logger::TEAM,
    //                       __FILE__": pass to (%.1f, %.1f) ball_speed+%.1f",
    //                       target_point.x, target_point.y,
    //                       ball_speed );
    //         Body_KickOneStep( target_point,
    //                           ball_speed
    //                           ).execute( agent );
    //         agent->setNeckAction( new Neck_ScanField() );
    //         return;
    //     }
    // }

    //
    // kick to the nearest teammate
    //
    {
        const PlayerObject * receiver = wm.getTeammateNearestToBall( 10 );
        if ( receiver
             && receiver->distFromBall() < 10.0
             && receiver->pos().absX() < ServerParam::i().pitchHalfLength()
             && receiver->pos().absY() < ServerParam::i().pitchHalfWidth() )
        {
            Vector2D target_point = receiver->inertiaFinalPoint();
            target_point.x += 0.5;

            double ball_move_dist = wm.ball().pos().dist( target_point );
            int ball_reach_step
                = static_cast< int >( std::ceil( calc_length_geom_series( max_ball_speed,
                                                                          ball_move_dist,
                                                                          ServerParam::i().ballDecay() ) ) );
            double ball_speed = 0.0;
            if ( ball_reach_step > 3 )
            {
                ball_speed = calc_first_term_geom_series( ball_move_dist,
                                                          ServerParam::i().ballDecay(),
                                                          ball_reach_step );
            }
            else
            {
                ball_speed = calc_first_term_geom_series_last( 1.4,
                                                               ball_move_dist,
                                                               ServerParam::i().ballDecay() );
                ball_reach_step
                    = static_cast< int >( std::ceil( calc_length_geom_series( ball_speed,
                                                                              ball_move_dist,
                                                                              ServerParam::i().ballDecay() ) ) );
            }

            ball_speed = std::min( ball_speed, max_ball_speed );

            agent->debugClient().addMessage( "KickIn:ForcePass%.3f", ball_speed );
            agent->debugClient().setTarget( target_point );

            dlog.addText( Logger::TEAM,
                          __FILE__":  kick to nearest teammate (%.1f %.1f) speed=%.2f",
                          target_point.x, target_point.y,
                          ball_speed );
            Body_KickOneStep( target_point,
                              ball_speed
                              ).execute( agent );
            agent->setNeckAction( new Neck_ScanField() );
            return;
        }
    }

    //
    // clear
    //

    //
    // turn to ball
    //

    if ( ( wm.ball().angleFromSelf() - wm.self().body() ).abs() > 1.5 )
    {
        agent->debugClient().addMessage( "KickIn:Advance:TurnToBall" );
        dlog.addText( Logger::TEAM,
                      __FILE__":  clear. turn to ball" );

        Body_TurnToBall().execute( agent );
        agent->setNeckAction( new Neck_ScanField() );
        return;
    }

    //
    // advance ball
    //

    if ( wm.self().pos().x < 20.0 )
    {
        agent->debugClient().addMessage( "KickIn:Advance" );

        dlog.addText( Logger::TEAM,
                      __FILE__": advance(1)" );
        Body_AdvanceBall().execute( agent );
        agent->setNeckAction( new Neck_ScanField() );
        return;
    }

    //
    // kick to the opponent side corner
    //
    {
        agent->debugClient().addMessage( "KickIn:ForceAdvance" );

        Vector2D target_point( ServerParam::i().pitchHalfLength() - 2.0,
                               ( ServerParam::i().pitchHalfWidth() - 5.0 )
                               * ( 1.0 - ( wm.self().pos().x
                                           / ServerParam::i().pitchHalfLength() ) ) );
        if ( wm.self().pos().y < 0.0 )
        {
            target_point.y *= -1.0;
        }
        // enforce one step kick
        dlog.addText( Logger::TEAM,
                      __FILE__": advance(2) to (%.1f, %.1f)",
                      target_point.x, target_point.y );
        Body_KickOneStep( target_point,
                          ServerParam::i().ballSpeedMax()
                          ).execute( agent );
        agent->setNeckAction( new Neck_ScanField() );
    }
}

/*-------------------------------------------------------------------*/
/*!

 */
bool
Bhv_SetPlayKickIn::doKickWait( PlayerAgent * agent )
{
    const WorldModel & wm = agent->world();

    const int real_set_play_count
        = static_cast< int >( wm.time().cycle() - wm.lastSetPlayStartTime().cycle() );

    if ( real_set_play_count >= ServerParam::i().dropBallTime() - 5 )
    {
        dlog.addText( Logger::TEAM,
                      __FILE__": (doKickWait) real set play count = %d > drop_time-10, force kick mode",
                      real_set_play_count );
        return false;
    }

    if ( Bhv_SetPlay::is_delaying_tactics_situation( agent ) )
    {
        agent->debugClient().addMessage( "KickIn:Delaying" );
        dlog.addText( Logger::TEAM,
                      __FILE__": (doKickWait) delaying" );

        Body_TurnToPoint( Vector2D( 0.0, 0.0 ) ).execute( agent );
        agent->setNeckAction( new Neck_ScanField() );
        return true;
    }

    if ( wm.teammatesFromBall().empty() )
    {
        agent->debugClient().addMessage( "KickIn:NoTeammate" );
        dlog.addText( Logger::TEAM,
                      __FILE__": (doKickWait) no teammate" );

        Body_TurnToPoint( Vector2D( 0.0, 0.0 ) ).execute( agent );
        agent->setNeckAction( new Neck_ScanField() );
        return true;
    }

    // P07: SAQUE DE BANDA RAPIDO en campo rival. Esperar (stamina 90%,
    // set_play_count>3) le regala al rival 4-15 ciclos para cerrar la
    // salida. Si hay un companero libre cerca, se saca ya.
    if ( wm.gameMode().type() == GameMode::KickIn_
         && wm.ball().pos().x > 0.0
         && wm.getSetPlayCount() >= 2
         && wm.seeTime() == wm.time() )
    {
        for ( const PlayerObject * tm : wm.teammatesFromBall() )
        {
            if ( ! tm || tm->goalie() || tm->posCount() > 2 ) continue;
            if ( tm->distFromBall() > 15.0 ) break;
            if ( tm->distFromBall() < 4.0 ) continue;
            const PlayerObject * opp = static_cast< const PlayerObject * >( 0 );
            double opp_d = 1000.0;
            for ( const PlayerObject * op : wm.opponents() )
            {
                if ( ! op || op->posCount() > 5 ) continue;
                const double d = op->pos().dist( tm->pos() );
                if ( d < opp_d ) { opp_d = d; opp = op; }
            }
            if ( ! opp || opp_d > 4.5 )
            {
                agent->debugClient().addMessage( "KickIn:Quick" );
                dlog.addText( Logger::TEAM,
                              __FILE__": (doKickWait) quick kick-in, free mate %d",
                              tm->unum() );
                return false;
            }
        }
    }

    if ( wm.getSetPlayCount() <= 3 )
    {
        agent->debugClient().addMessage( "KickIn:Wait%d", wm.getSetPlayCount() );
        dlog.addText( Logger::TEAM,
                      __FILE__": (doKickWait) wait teammates" );

        Body_TurnToBall().execute( agent );
        agent->setNeckAction( new Neck_ScanField() );
        return true;
    }

    if ( wm.getSetPlayCount() >= 15
         && wm.seeTime() == wm.time()
         && wm.self().stamina() > ServerParam::i().staminaMax() * 0.6 )
    {
        dlog.addText( Logger::TEAM,
                      __FILE__": (doKickWait) set play count = %d, force kick mode",
                      wm.getSetPlayCount() );
        return false;
    }

    if ( wm.seeTime() != wm.time()
         || wm.self().stamina() < ServerParam::i().staminaMax() * 0.9 )
    {
        Body_TurnToBall().execute( agent );
        agent->setNeckAction( new Neck_ScanField() );

        agent->debugClient().addMessage( "KickIn:Wait%d", wm.getSetPlayCount() );
        dlog.addText( Logger::TEAM,
                      __FILE__": (doKickWait) no see or recover" );
        return true;
    }

    return false;
}

/*-------------------------------------------------------------------*/
/*!

 */
void
Bhv_SetPlayKickIn::doMove( PlayerAgent * agent )
{
    const WorldModel & wm = agent->world();

    Vector2D target_point = Strategy::i().getPosition( wm.self().unum() );

    // P06: ocupacion de slots en corner propio
    if ( kUseCornerPlay && is_our_corner( wm ) )
    {
        const int slot = corner_slot_of( wm, wm.self().unum() );
        if ( slot >= 0 )
        {
            Vector2D slots[kCornerSlots];
            corner_slots( wm, slots );
            target_point = slots[slot];
            agent->debugClient().addMessage( "CornerSlot%d", slot );
        }
    }

    bool avoid_opponent = false;
    if ( wm.self().stamina() > ServerParam::i().staminaMax() * 0.9 )
    {
        const PlayerObject * nearest_opp = wm.getOpponentNearestToSelf( 5 );

        if ( nearest_opp
             && nearest_opp->pos().dist( target_point ) < 3.0 )
        {
            Vector2D add_vec = ( wm.ball().pos() - target_point );
            add_vec.setLength( 3.0 );

            long time_val = wm.time().cycle() % 60;
            if ( time_val < 20 )
            {

            }
            else if ( time_val < 40 )
            {
                target_point += add_vec.rotatedVector( 90.0 );
            }
            else
            {
                target_point += add_vec.rotatedVector( -90.0 );
            }

            target_point.x = min_max( - ServerParam::i().pitchHalfLength(),
                                      target_point.x,
                                      + ServerParam::i().pitchHalfLength() );
            target_point.y = min_max( - ServerParam::i().pitchHalfWidth(),
                                      target_point.y,
                                      + ServerParam::i().pitchHalfWidth() );
            avoid_opponent = true;
        }
    }

    double dash_power = Bhv_SetPlay::get_set_play_dash_power( agent );
    double dist_thr = wm.ball().distFromSelf() * 0.07;
    if ( dist_thr < 1.0 ) dist_thr = 1.0;

    agent->debugClient().addMessage( "KickInMove" );
    agent->debugClient().setTarget( target_point );

    double kicker_ball_dist = ( ! wm.teammatesFromBall().empty()
                                ? wm.teammatesFromBall().front()->distFromBall()
                                : 1000.0 );


    if ( ! Body_GoToPoint( target_point,
                           dist_thr,
                           dash_power
                           ).execute( agent ) )
    {
        // already there
        if ( kicker_ball_dist > 1.0 )
        {
            agent->doTurn( 120.0 );
        }
        else
        {
            Body_TurnToBall().execute( agent );
        }
    }

    Vector2D my_inertia = wm.self().inertiaFinalPoint();
    double wait_dist_buf = ( avoid_opponent
                             ? 10.0
                             : wm.ball().pos().dist( target_point ) * 0.2 + 6.0 );

    if ( my_inertia.dist( target_point ) > wait_dist_buf
         || wm.self().stamina() < rcsc::ServerParam::i().staminaMax() * 0.7 )
    {
        if ( ! wm.self().staminaModel().capacityIsEmpty() )
        {
            agent->debugClient().addMessage( "Sayw" );
            agent->addSayMessage( new WaitRequestMessage() );
        }
    }

    if ( kicker_ball_dist > 3.0 )
    {
        agent->setViewAction( new View_Wide() );
        agent->setNeckAction( new Neck_ScanField() );
    }
    else if ( wm.ball().distFromSelf() > 10.0
              || kicker_ball_dist > 1.0 )
    {
        agent->setNeckAction( new Neck_TurnToBallOrScan( 0 ) );
    }
    else
    {
        agent->setNeckAction( new Neck_TurnToBall() );
    }
}
