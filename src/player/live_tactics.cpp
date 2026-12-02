// -*-c++-*-

#include "live_tactics.h"

#include <fstream>
#include <sstream>
#include <string>

namespace {
const int kReloadEvery = 20;
const int kMaxAge = 140;  // el Python publica cada 50 ciclos
}

LiveTactics &
LiveTactics::i()
{
    static LiveTactics instance;
    return instance;
}

void
LiveTactics::update( const int current_cycle )
{
    // Un ciclo menor significa partido nuevo. No reutilizar la decisión anterior.
    if ( current_cycle < M_last_check )
    {
        M_active = false;
        M_decision_cycle = -1000;
        M_last_check = -1000;
    }
    if ( current_cycle - M_last_check < kReloadEvery ) return;
    M_last_check = current_cycle;

    std::ifstream input( "./tactica_msn_live.conf" );
    if ( ! input.good() )
    {
        M_active = false;
        return;
    }

    int decision_cycle = -1000;
    Mode mode = Balanced;
    Lane lane = CenterLane;
    double confidence = 0.0;
    double risk = 0.5;
    std::string line;
    while ( std::getline( input, line ) )
    {
        if ( line.empty() || line[0] == '#' ) continue;
        std::istringstream parser( line );
        std::string key;
        parser >> key;
        if ( key == "cycle" )
        {
            parser >> decision_cycle;
        }
        else if ( key == "mode" )
        {
            std::string value;
            parser >> value;
            if ( value == "ataque" ) mode = Attack;
            else if ( value == "defensa" ) mode = Defense;
            else mode = Balanced;
        }
        else if ( key == "lane" )
        {
            std::string value;
            parser >> value;
            if ( value == "izquierda" ) lane = LeftLane;
            else if ( value == "derecha" ) lane = RightLane;
            else lane = CenterLane;
        }
        else if ( key == "confidence" )
        {
            parser >> confidence;
        }
        else if ( key == "risk" )
        {
            parser >> risk;
        }
    }

    // También rechaza archivos de un partido anterior que van por delante.
    if ( decision_cycle < 0
         || current_cycle - decision_cycle > kMaxAge
         || decision_cycle - current_cycle > kReloadEvery )
    {
        M_active = false;
        return;
    }

    M_decision_cycle = decision_cycle;
    M_mode = mode;
    M_lane = lane;
    M_confidence = confidence;
    M_risk = risk;
    M_active = true;
}
